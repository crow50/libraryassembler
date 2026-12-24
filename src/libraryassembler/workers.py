"""The background worker: one thread in the server process that does the library's patient work (spec 4.8, #153).

Every ``INTERVAL`` seconds a tick takes in what has settled in the drop folder and places anything identified and still
waiting. A tick that fails is logged and the next one runs; the thread is a daemon and stops with the server. All work
state is in the database, so a restart loses nothing (spec rule 1).
"""
from __future__ import annotations

import atexit
import threading
import time
from collections.abc import Callable
from pathlib import Path

from flask import Flask

from .database import session_scope
from .ingestion import dropfolder, identify, leftovers, recovery
from .provenance.vocabulary import Through
from .settings import service as settings

#: Seconds between ticks (spec section 8: drop folder poll 30 s).
INTERVAL = 30.0


def tick(app: Flask, watcher: dropfolder.Watcher, now: float | None = None) -> dict[str, int]:
    """One round of work. Returns what it did, for the log and for tests."""
    done = {"taken_in": 0, "placed": 0, "swept": 0, "purged": 0}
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
    return done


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
