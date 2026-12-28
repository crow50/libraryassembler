"""The background worker: one thread in the server process that does the library's patient work (spec 4.8, #153).

Every ``INTERVAL`` seconds a tick takes in what has settled in the drop folder, places anything identified and still
waiting, sweeps and purges leftovers and removed copies whose retention is over, and once a day, after 03:00, it runs
truth discovery (ADR 0008). A tick that fails is logged and the next one runs; the thread is a daemon and stops with
the server. All work state is in the database, so a restart loses nothing
(spec rule 1).
"""
from __future__ import annotations

import atexit
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask

from .database import session_scope
from .follows import service as follows
from . import backups
from .library import bulk
from .notifications import service as notifications
from .notifications import watch as notice
from .ingestion import dropfolder, identify, leftovers, recovery, recycle
from .provenance.vocabulary import Through
from .refusal import Refusal
from .retrieval import grabs, indexers
from .settings import service as settings
from .truth import nightly
from .wantlists import matching, queue

#: Seconds between ticks (spec section 8: drop folder poll 30 s).
INTERVAL = 30.0


def tick(app: Flask, watcher: dropfolder.Watcher, now: float | None = None,
         wall: datetime | None = None) -> dict[str, int]:
    """One round of work. Returns what it did, for the log and for tests. ``wall`` is the date and time, for the
    nightly job; ``now`` is the monotonic clock the drop folder settles by."""
    done = {"taken_in": 0, "placed": 0, "swept": 0, "purged": 0, "recycled_purged": 0, "truth": 0, "prowlarr": 0,
            "grabs": 0, "wantlists": 0, "queued": 0, "follows": 0, "notified": 0, "sent": 0, "bulk": 0, "backups": 0}
    clock = time.monotonic() if now is None else now
    acting = identify.library_acting(Through.BACKGROUND)
    with app.app_context():
        with session_scope(app) as session:
            folder = settings.get(session, "drop_folder")
        if folder:
            for entry in watcher.scan(Path(folder), clock):
                try:
                    with session_scope(app) as session:
                        arrival = dropfolder.take_in(session, acting, Path(folder), entry, watcher)
                        if arrival is not None:
                            identify.identify_arrival(session, acting, arrival)
                            done["taken_in"] += 1
                except Exception:  # noqa: BLE001 - one bad entry must not stop the rest, or the worker
                    app.logger.exception("The drop folder entry %s could not be taken in", entry.name)
        with session_scope(app) as session:
            done["placed"] = sum(1 for item in recovery.organize_waiting(session, acting) if item.state == "organized")
        with session_scope(app) as session:
            done["swept"] = sum(moved.files for moved in leftovers.sweep(session))
            done["purged"] = leftovers.purge(session)
            done["recycled_purged"] = recycle.purge(session, acting)
        done["truth"] = _discover(app, wall or datetime.now(timezone.utc))
        done["prowlarr"] = _read_prowlarr(app, wall or datetime.now(timezone.utc))
        done["grabs"] = _retrieve(app, wall or datetime.now(timezone.utc))
        done["wantlists"] = _wantlists(app, wall or datetime.now(timezone.utc))
        done["queued"] = _queued(app, wall or datetime.now(timezone.utc))
        done["follows"] = _follows(app, wall or datetime.now(timezone.utc))
        done["notified"], done["sent"] = _notify(app, wall or datetime.now(timezone.utc))
        done["bulk"] = _bulk(app, wall or datetime.now(timezone.utc), acting)
        done["backups"] = _backup(app, wall or datetime.now(timezone.utc), acting)
    return done


#: How long a nightly run that failed waits before the worker tries it again.
RETRY_AFTER = timedelta(hours=1)


def _discover(app: Flask, wall: datetime) -> int:
    """The nightly truth discovery run (ADR 0008), once a day. A failure is logged and tried again in an hour, not at
    every tick."""
    retry = app.extensions.get("truth_retry_after")
    if retry is not None and wall < retry:
        return 0
    try:
        with session_scope(app) as session:
            if not nightly.due(session, wall):
                return 0
            nightly.run(session, now=wall)
        return 1
    except Exception:  # noqa: BLE001 - a failed run must not stop the rest of the worker's work
        app.logger.exception("The nightly truth discovery run failed; it will be tried again in an hour")
        app.extensions["truth_retry_after"] = wall + RETRY_AFTER
        return 0


def _retrieve(app: Flask, wall: datetime) -> int:
    """Follow every live grab and start the searches that are due (spec 4.6). One failed round is logged and the next
    one tried; each grab is its own small transaction, so one that goes wrong stops no other."""
    try:
        with session_scope(app) as session:
            done = grabs.tick(session, wall)
        return done["polled"] + done["searched"]
    except Exception:  # noqa: BLE001 - the worker outlives any one failure
        app.logger.exception("The retrieval round failed")
        return 0


def _wantlists(app: Flask, wall: datetime) -> int:
    """Match the next few entries of the want lists that are still being read, in list order (spec 4.7): the providers
    are asked about one a second, so a long list takes as many rounds as its pace says."""
    try:
        with session_scope(app) as session:
            return matching.tick(session, identify.library_acting(Through.BACKGROUND), now=wall)
    except Exception:  # noqa: BLE001 - the worker outlives any one failure
        app.logger.exception("Matching a want list failed")
        return 0


def _queued(app: Flask, wall: datetime) -> int:
    """Make the next few confirmed want list entries wanted, in list order (spec 4.7: a paced queue)."""
    try:
        with session_scope(app) as session:
            return queue.tick(session, identify.library_acting(Through.BACKGROUND), now=wall)
    except Exception:  # noqa: BLE001 - the worker outlives any one failure
        app.logger.exception("Wanting the confirmed entries of a want list failed")
        return 0


def _follows(app: Flask, wall: datetime) -> int:
    """Sync the follow that has waited longest, when its week is up (spec 4.11: weekly, one at a time)."""
    try:
        with session_scope(app) as session:
            return follows.tick(session, identify.library_acting(Through.BACKGROUND), now=wall)
    except Exception:  # noqa: BLE001 - the worker must go on
        app.logger.exception("Syncing the follows failed")
        return 0


def _notify(app: Flask, wall: datetime) -> tuple[int, int]:
    """Notice what changed and queue a message for it, then send what is due, each message in its own session so the
    database is not held while a slow service answers, and forget the old log (spec 4.13). Returns (queued, sent)."""
    queued = sent = 0
    try:
        with session_scope(app) as session:
            queued = notice.scan(session, wall)
        with session_scope(app) as session:
            ids = notifications.due_ids(session, wall)
        for message_id in ids:
            with session_scope(app) as session:
                sent += int(notifications.deliver_one(session, message_id, wall))
        with session_scope(app) as session:
            notifications.purge(session, wall)
    except Exception:  # noqa: BLE001 - the worker must go on
        app.logger.exception("Sending notifications failed")
    return queued, sent


def _bulk(app: Flask, wall: datetime, acting) -> int:
    """A step of the bulk preview job that is planning, running or being undone (spec 4.12, #265)."""
    try:
        with session_scope(app) as session:
            return bulk.tick(session, acting, wall)
    except Exception:  # noqa: BLE001 - the worker must go on
        app.logger.exception("A bulk job step failed")
        return 0


def _backup(app: Flask, wall: datetime, acting) -> int:
    """The scheduled backup, when the household asked for one and it is due (ADR 0006, #267). A failure is told to the
    notification targets and shown on the System page; it does not stop the worker."""
    try:
        with session_scope(app) as session:
            if not backups.due(session, wall):
                return 0
            try:
                backups.run(session, acting, app.config["APP_CONFIG"], scheduled=True, now=wall)
            except Refusal:
                return 0  # said and kept (the error, the notice): the note is committed with this session
        return 1
    except Exception:  # noqa: BLE001 - the worker must go on
        app.logger.exception("The scheduled backup failed")
        return 0


def _read_prowlarr(app: Flask, wall: datetime) -> int:
    """Read Prowlarr's list of indexers once a day (spec 4.6). A read that failed is tried again in an hour."""
    retry = app.extensions.get("prowlarr_retry_after")
    if retry is not None and wall < retry:
        return 0
    try:
        with session_scope(app) as session:
            if not indexers.refresh_due(session, wall):
                return 0
            done = indexers.read_prowlarr(session, now=wall)
        if done.error:
            app.logger.warning("Prowlarr could not be read: %s", done.error)
            app.extensions["prowlarr_retry_after"] = wall + indexers.RETRY_AFTER
            return 0
        return 1
    except Exception:  # noqa: BLE001 - a failed read must not stop the rest of the worker's work
        app.logger.exception("Reading Prowlarr failed; it will be tried again in an hour")
        app.extensions["prowlarr_retry_after"] = wall + indexers.RETRY_AFTER
        return 0


class Worker(threading.Thread):
    def __init__(self, app: Flask, interval: float = INTERVAL, sleep: Callable[[float], bool] | None = None) -> None:
        super().__init__(name="libraryassembler-worker", daemon=True)
        self.app, self.interval = app, interval
        self.watcher = dropfolder.Watcher()
        self._stop_event = threading.Event()
        self._wait = sleep or self._stop_event.wait

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                tick(self.app, self.watcher)
            except Exception:  # noqa: BLE001 - the loop outlives any one failure
                self.app.logger.exception("The background worker's tick failed")
            if self._wait(self.interval):
                break

    def stop(self) -> None:
        self._stop_event.set()


def start(app: Flask, interval: float = INTERVAL) -> Worker:
    """Start the worker and make sure it is stopped, and waited for, when the process exits."""
    worker = Worker(app, interval)
    app.extensions["worker"] = worker
    worker.start()
    atexit.register(_stop, worker)
    return worker


def _stop(worker: Worker) -> None:
    worker.stop()
    if worker.is_alive():
        worker.join(timeout=10)


__all__ = ["INTERVAL", "Worker", "start", "tick"]
