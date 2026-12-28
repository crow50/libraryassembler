"""Backups from Settings: one routine, run by the command, the button and the schedule (ADR 0006 as amended, #267).

``backup.make_backup`` writes the copy. This module decides where it goes, keeps the newest N, remembers when the
last good one was made and why the last one failed, tells the notification targets when a **scheduled** one fails, and
records each backup on the provenance spine. Only admins start one or change the settings.

**A backup is never given out.** It holds every secret in plain text, so nothing here (and no route, API endpoint or
MCP tool) returns a backup file: the page lists them by name, date and size and says where they are. Restoring stays
a command-line step before the first start (``docs/restore.md``): a running library cannot safely replace its own
database.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from . import reasons
from .backup import BackupError, BackupResult, make_backup
from .config import AppConfig
from .datadir import CONFIG_NAME, DATABASE_NAME, KEY_NAME
from .members.roles import Area, require
from .members.service import Acting
from .provenance import recording
from .provenance.recording import Cause
from .provenance.vocabulary import ActivityKind, ActivityOutcome
from .refusal import Refusal
from .settings import service as settings

PREFIX = "libraryassembler-backup-"
_NAME = re.compile(rf"^{PREFIX}\d{{8}}-\d{{6}}$")
_OURS = {DATABASE_NAME, CONFIG_NAME, KEY_NAME, "libraryassembler.dump"}
INTERVAL = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
#: After a failed scheduled backup, how long before the next try, so a full disk is not hammered every 30 seconds.
RETRY_AFTER = timedelta(hours=6)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def folder_for(session: Session, config: AppConfig) -> Path:
    """Where backups go: the household's folder, else ``backups`` inside the data directory."""
    chosen = settings.get(session, "backup_folder")
    if chosen:
        return Path(str(chosen)).expanduser()
    if config.home is None:
        raise BackupError("This configuration did not come from a data directory, so there is nowhere to back up to.")
    return config.home / "backups"


def folder_if_any(session: Session, config: AppConfig) -> Path | None:
    """The same folder, or ``None`` for a configuration that has no data directory (built in code, as in tests)."""
    try:
        return folder_for(session, config)
    except BackupError:
        return None


@dataclass(frozen=True, slots=True)
class Info:
    name: str
    made_at: datetime
    size: int


def listing(session: Session, config: AppConfig) -> list[Info]:
    """The backups this library made, newest first: name, when and how big. Never their contents."""
    folder = folder_if_any(session, config)
    found = []
    if folder is not None and folder.is_dir():
        for entry in folder.iterdir():
            if entry.is_dir() and _NAME.match(entry.name):
                files = [path for path in entry.iterdir() if path.is_file()]
                made = datetime.strptime(entry.name[len(PREFIX):], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
                found.append(Info(entry.name, made, sum(path.stat().st_size for path in files)))
    return sorted(found, key=lambda info: info.name, reverse=True)


def _prune(session: Session, config: AppConfig) -> int:
    """Remove the backups beyond the newest N. Only a folder named as this library names its own, holding only the files
    it makes, is ever removed."""
    keep = int(settings.get(session, "backup_keep"))
    folder = folder_for(session, config)
    removed = 0
    for info in listing(session, config)[keep:]:
        path = folder / info.name
        if all(child.is_file() and child.name in _OURS for child in path.iterdir()):
            shutil.rmtree(path)
            removed += 1
    return removed


def last(session: Session) -> tuple[str | None, str | None]:
    """When the last good backup was made, and why the last attempt failed (``None`` when it did not)."""
    return settings.get(session, "backup_last_ok"), settings.get(session, "backup_last_error")


def run(session: Session, acting: Acting, config: AppConfig, *, scheduled: bool = False,
        now: datetime | None = None) -> BackupResult:
    """Make a backup now. Admins only unless the library's own schedule is asking. Raises ``Refusal``
    (``backup_failed``) with what went wrong; a failed scheduled backup also reaches the notification targets."""
    if not scheduled:
        require(acting.role, Area.HOUSEHOLD_SETTINGS)
    when = now or _now()
    settings.remember(session, "backup_last_try", when.isoformat(), when)
    try:
        result = make_backup(config, folder_for(session, config), when)
    except (BackupError, OSError) as error:
        problem = str(error) if isinstance(error, BackupError) else (error.strerror or str(error))
        settings.remember(session, "backup_last_error", problem[:500], when)
        recording.record(session, ActivityKind.BACKUP_MADE, acting.actor, through=acting.through,
                         outcome=ActivityOutcome.FAILED, cause=Cause("backup_failed", reasons.Outcome.ACCOUNT,
                                                                     {"problem": problem[:500]}), now=when)
        if scheduled:
            _tell(session, problem, when)
        raise Refusal("backup_failed", {"problem": problem[:500]}) from error
    settings.remember(session, "backup_last_ok", when.isoformat(), when)
    settings.remember(session, "backup_last_error", None, when)
    removed = _prune(session, config)
    recording.record(session, ActivityKind.BACKUP_MADE, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=when)
    _ = removed
    return result


def _tell(session: Session, problem: str, when: datetime) -> None:
    from .notifications import service as notifications
    from .notifications.events import Event

    notifications.enqueue(session, Event.NEEDS_ATTENTION, "The scheduled backup failed",
                          f"{problem} Nothing was backed up. Look at Settings, System.", "/settings/system", now=when)


def due(session: Session, now: datetime) -> bool:
    """Whether the schedule says a backup is due: it is on, the last good one is older than its interval, and a failed
    attempt is not tried again for a few hours."""
    interval = INTERVAL.get(str(settings.get(session, "backup_schedule")))
    if interval is None:
        return False
    tried = settings.get(session, "backup_last_try")
    if tried and settings.get(session, "backup_last_error") and now - datetime.fromisoformat(tried) < RETRY_AFTER:
        return False
    ok = settings.get(session, "backup_last_ok")
    return ok is None or now - datetime.fromisoformat(ok) >= interval


__all__ = ["INTERVAL", "Info", "PREFIX", "folder_for", "due", "last", "listing", "run"]
