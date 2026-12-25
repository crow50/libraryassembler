"""Leftovers: what an arrival leaves behind, kept visibly, deleted when retention is over (spec 4.8, #154).

When an arrival has nothing left to decide (no item queued, identified or being organized), every file in its
folder that no waiting item needs is a **leftover**: the evidence files that were read and dropped, extras that went
with no copy, the source a hardlink or copy placement kept. It moves into the root's ``leftovers`` area, where the
Activity page lists it with its age. After the retention period (the household's setting: a number of days, keep
for ever, or delete immediately) the file is deleted, and the arrival's empty folders with it.

Two rules make deleting safe. Only the library's own working folders are ever looked at: an arrival's folder is
inside ``{root}/.libraryassembler/`` and a download client's folder is never touched. And a file is deleted only
after its path is resolved and found to be inside a ``leftovers`` folder of that working folder.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..library import roots
from ..settings import service as settings
from .models import Arrival, ItemState, Leftover

#: States of an item the arrival is still working on: while one exists, nothing is swept.
_BUSY = {ItemState.QUEUED.value, ItemState.IDENTIFIED.value, ItemState.ORGANIZING.value}
_NEEDED = {state.value for state in ItemState} - {ItemState.ORGANIZED.value, ItemState.REMOVED.value}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _working(arrival: Arrival) -> Path | None:
    """The ``.libraryassembler`` folder an arrival's folder is in, or ``None`` if it is not in one."""
    origin = Path(arrival.origin)
    parents = origin.parents
    if len(parents) >= 2 and parents[1].name == roots.WORKING_FOLDER:
        return parents[1]
    return None


def _inside(path: Path, folder: Path) -> bool:
    try:
        return path.resolve().is_relative_to(folder.resolve())
    except OSError:
        return False


def _empty_dirs(top: Path) -> None:
    """Remove empty folders from the bottom up, ``top`` last. Only ever empty ones: ``rmdir`` refuses the rest."""
    for current, _, _ in os.walk(top, topdown=False):
        try:
            Path(current).rmdir()
        except OSError:
            pass


@dataclass(frozen=True, slots=True)
class Swept:
    arrival_id: int
    files: int


def sweep(session: Session, now: datetime | None = None) -> list[Swept]:
    """Move the leftovers of every settled arrival into its root's leftovers area. Returns what moved."""
    when = now or _now()
    mode = str(settings.get(session, "retention_mode"))
    swept: list[Swept] = []
    for arrival in session.scalars(select(Arrival).order_by(Arrival.id)):
        working = _working(arrival)
        origin = Path(arrival.origin)
        if working is None or not origin.is_dir() or any(item.state in _BUSY for item in arrival.items):
            continue
        needed = {file.path for item in arrival.items if item.state in _NEEDED for file in item.files}
        found = [path for path in sorted(origin.rglob("*")) if path.is_file()]
        moved = 0
        for path in found:
            relative = path.relative_to(origin).as_posix()
            if relative in needed or not _inside(path, working):
                continue
            target = working / "leftovers" / str(arrival.id) / relative
            size = path.stat().st_size
            if mode == "delete_now":
                path.unlink()
                session.add(Leftover(arrival_id=arrival.id, path=str(target), relative=relative, size=size,
                                     moved_at=when, deleted_at=when))
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():  # never overwrite: a second sweep of the same name keeps both
                    target = target.with_name(f"{target.name}.{int(when.timestamp())}")
                os.rename(path, target)
                session.add(Leftover(arrival_id=arrival.id, path=str(target), relative=relative, size=size,
                                     moved_at=when))
            moved += 1
        if moved:
            swept.append(Swept(arrival.id, moved))
            if not needed:
                _empty_dirs(origin)
    session.flush()
    return swept


def purge(session: Session, now: datetime | None = None, *, everything: bool = False) -> int:
    """Delete the leftovers whose retention is over (all of them with ``everything``). Returns how many were deleted.

    ``keep`` never deletes by age. A file is deleted only when it resolves to a place inside a ``leftovers`` folder of
    a working folder; anything else is left and not recorded as deleted.
    """
    when = now or _now()
    mode = str(settings.get(session, "retention_mode"))
    if mode == "keep" and not everything:
        return 0
    days = int(settings.get(session, "retention_days"))
    cutoff = when - timedelta(days=days)
    deleted = 0
    for leftover in session.scalars(select(Leftover).where(Leftover.deleted_at.is_(None)).order_by(Leftover.id)):
        if not everything and mode == "days" and leftover.moved_at > cutoff:
            continue
        path = Path(leftover.path)
        working = next((parent for parent in path.parents if parent.name == roots.WORKING_FOLDER), None)
        if working is None or not _inside(path, working / "leftovers"):
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            continue
        leftover.deleted_at = when
        deleted += 1
        _empty_dirs(working / "leftovers" / str(leftover.arrival_id))
    session.flush()
    return deleted


def waiting(session: Session) -> list[Leftover]:
    """The leftovers still on disk, oldest first, for the Activity page."""
    return list(session.scalars(select(Leftover).where(Leftover.deleted_at.is_(None)).order_by(Leftover.id)))


def goes_at(session: Session, leftover: Leftover) -> datetime | None:
    """When a leftover will be deleted, or ``None`` if the household keeps them."""
    mode = str(settings.get(session, "retention_mode"))
    if mode != "days":
        return None
    return leftover.moved_at + timedelta(days=int(settings.get(session, "retention_days")))


__all__ = ["Swept", "goes_at", "purge", "sweep", "waiting"]
