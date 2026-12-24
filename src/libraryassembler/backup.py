"""The backup command: a consistent copy of the database with ``config.toml`` and the session key (ADR 0006, #122).

It runs while the library runs. On SQLite it uses SQLite's online backup, which copies a consistent snapshot of the
database however busy it is, then checks the copy. On PostgreSQL the database's own dump tool is the way to back it up,
so the command says so and copies only ``config.toml`` and the key file.

A backup holds every secret in plain text (indexer keys, the Hardcover token, the session key), exactly as the data
directory does, so everything made here is for its owner alone and the documents say to keep it as carefully.

Restoring is a step on the command line before the first start (``docs/restore.md``).
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import make_url

from .config import AppConfig
from .datadir import CONFIG_NAME, DATABASE_NAME, KEY_NAME, PRIVATE_DIRECTORY, PRIVATE_FILE


class BackupError(Exception):
    """The backup could not be made. The message says why and what to do."""


@dataclass(frozen=True, slots=True)
class BackupResult:
    folder: Path
    files: tuple[tuple[str, int], ...]  # name and size
    #: ``None`` when the database was copied; else the sentence saying how to back it up.
    database_note: str | None


def _private_directory(path: Path) -> Path:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir(mode=PRIVATE_DIRECTORY)
        path.chmod(PRIVATE_DIRECTORY)
    return path


def _copy_private(source: Path, target: Path) -> None:
    """Copy a file so that it is owner-only from its first byte."""
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE)
    with os.fdopen(descriptor, "wb") as out, source.open("rb") as handle:
        shutil.copyfileobj(handle, out)


def _backup_sqlite(database: Path, target: Path) -> None:
    if not database.is_file():
        raise BackupError(f"There is no database at {database}. Nothing was backed up.")
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE)
    os.close(descriptor)
    source = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=30)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)  # a consistent snapshot, while the library keeps writing
        verdict = copy.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.Error as error:
        raise BackupError(f"SQLite could not copy the database: {error}") from error
    finally:
        copy.close()
        source.close()
    if verdict != "ok":
        raise BackupError(f"The copy of the database failed SQLite's own check ({verdict}); it was not trusted. "
                          "Try again.")


def _postgresql_note(url_text: str) -> str:
    url = make_url(url_text)
    where = f" -h {url.host}" if url.host else ""
    port = f" -p {url.port}" if url.port else ""
    user = f" -U {url.username}" if url.username else ""
    return (f"The database is PostgreSQL, which this command does not copy. Back it up with its own tool, for example "
            f"pg_dump{where}{port}{user} -Fc {url.database} > libraryassembler.dump, and keep that with this backup. "
            f"{CONFIG_NAME} and the session key were copied.")


def make_backup(config: AppConfig, destination: Path, now: datetime | None = None) -> BackupResult:
    """Make a backup in a new folder inside ``destination``. Returns where it is and what is in it."""
    if config.home is None:
        raise BackupError("This configuration did not come from a data directory, so there is nothing to back up.")
    moment = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    parent = _private_directory(Path(destination).expanduser())
    folder = parent / f"libraryassembler-backup-{moment}"
    if folder.exists():
        raise BackupError(f"{folder} already exists: a backup was made in this same second. Wait a second and run it "
                          "again.")
    _private_directory(folder)
    url = make_url(config.database_url)
    note = None
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        _backup_sqlite(Path(url.database), folder / DATABASE_NAME)
    elif url.get_backend_name() == "sqlite":
        raise BackupError("The database is in memory, so there is nothing to back up.")
    else:
        note = _postgresql_note(config.database_url)
    for name in (CONFIG_NAME, KEY_NAME):
        source = config.home / name
        if not source.is_file():
            raise BackupError(f"{source} is missing, so this is not a complete data directory. The backup in "
                              f"{folder} is incomplete: do not rely on it.")
        _copy_private(source, folder / name)
    files = tuple((path.name, path.stat().st_size) for path in sorted(folder.iterdir()))
    return BackupResult(folder, files, note)


__all__ = ["BackupError", "BackupResult", "make_backup"]
