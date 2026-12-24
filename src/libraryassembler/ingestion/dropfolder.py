"""The drop folder: noticing what was put there, and taking it in (spec 4.8, ADR 0007, #153).

Events do not cross network mounts, so the folder is polled. A top-level file, or a top-level folder with everything
in it, is *ready* when none of its files has changed size or modification time for ``SETTLE_SECONDS`` (and none looks
like an unfinished download). A ready entry is **copied** into the staging folder of the root its formats belong to (it
may be on another filesystem), hashed as it is copied, and only then removed from the drop folder; a copy that fails
leaves the source alone. What was copied is then identified and organized like an upload, with no browser-sized
limits.

Files of a format neither kind takes stay where they are; a folder that mixes books with audiobooks is left for a
person.
"""
from __future__ import annotations

import os
import posixpath
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from ..library import roots
from ..library.kinds import MediaKind
from ..members.service import Acting
from . import service, split
from .models import Arrival, Source

#: A file is ready when its size and modification time have not moved for this long (spec section 6, fixed in code).
SETTLE_SECONDS = 60.0
#: Names of files a download tool is still writing.
_UNFINISHED = (".part", ".tmp", ".crdownload", ".partial", ".!qb", ".download", "~")


def _unfinished(name: str) -> bool:
    return name.startswith(".") or name.lower().endswith(_UNFINISHED)


@dataclass(frozen=True, slots=True)
class Entry:
    """One thing in the drop folder: a file, or a folder with everything in it. ``files`` are relative to the folder."""

    name: str
    files: tuple[str, ...]


@dataclass(slots=True)
class Watcher:
    """Remembers what each entry looked like and since when, between polls."""

    settle: float = SETTLE_SECONDS
    seen: dict[str, tuple[tuple, float]] = field(default_factory=dict)
    #: Entries whose source could not be removed after being copied: not taken in again until they change.
    stuck: dict[str, tuple] = field(default_factory=dict)

    def scan(self, folder: Path, now: float) -> list[Entry]:
        """The entries that have settled."""
        found: dict[str, tuple[tuple, Entry]] = {}
        try:
            children = sorted(folder.iterdir(), key=lambda path: path.name)
        except OSError:
            return []
        for child in children:
            if child.name.startswith("."):
                continue
            entry = self._entry(folder, child)
            if entry is not None:
                found[child.name] = entry
        self.seen = {name: value for name, value in self.seen.items() if name in found}
        self.stuck = {name: value for name, value in self.stuck.items() if name in found}
        ready: list[Entry] = []
        for name, (signature, entry) in found.items():
            before = self.seen.get(name)
            if before is None or before[0] != signature:
                self.seen[name] = (signature, now)
                continue
            if now - before[1] >= self.settle and self.stuck.get(name) != signature:
                ready.append(entry)
        return ready

    def _entry(self, folder: Path, child: Path) -> tuple[tuple, Entry] | None:
        """``(signature, entry)`` or ``None`` if it is not a thing to look at yet (empty, unreadable or unfinished)."""
        try:
            if child.is_file():
                if _unfinished(child.name):
                    return None
                stat = child.stat()
                return ((child.name, stat.st_size, stat.st_mtime_ns), Entry(child.name, (child.name,)))
            if not child.is_dir():
                return None
            files, parts = [], []
            for current, _, names in os.walk(child):
                for name in sorted(names):
                    path = Path(current) / name
                    if name.startswith("."):
                        continue
                    if _unfinished(name):
                        return None  # a download is still going in this folder
                    stat = path.stat()
                    relative = path.relative_to(folder).as_posix()
                    files.append(relative)
                    parts.append((relative, stat.st_size, stat.st_mtime_ns))
            return (tuple(parts), Entry(child.name, tuple(files))) if files else None
        except OSError:
            return None

    def source_stuck(self, entry: Entry) -> None:
        if entry.name in self.seen:
            self.stuck[entry.name] = self.seen[entry.name][0]


def kind_of(session: Session, entry: Entry) -> MediaKind | None:
    """The kind an entry's formats belong to, or ``None`` when no format is taken or both kinds' are present."""
    kinds = set()
    for kind in MediaKind:
        formats = set(roots.formats_for(session, kind))
        if any(split.extension(path) in formats for path in entry.files):
            kinds.add(kind)
    return next(iter(kinds)) if len(kinds) == 1 else None


def take_in(session: Session, acting: Acting, folder: Path, entry: Entry, watcher: Watcher | None = None
            ) -> Arrival | None:
    """Copy an entry into the library's staging, then remove it from the drop folder. ``None`` if it is not taken."""
    kind = kind_of(session, entry)
    if kind is None or roots.root_for(session, kind) is None:
        return None
    wanted = set(roots.formats_for(session, kind)) | split.EXTRA_FORMATS | split.EVIDENCE_FORMATS
    # Only what the kind takes is copied (and later removed); anything else stays for the household.
    taking = [path for path in entry.files if split.extension(path) in wanted]
    # Inside a folder entry the paths keep the folder; a lone file has just its name.
    with ExitStack() as stack:
        streams = [(path, stack.enter_context(open(folder / path, "rb"))) for path in taking]
        arrival = service.receive(session, acting, kind.value, streams, source=Source.DROP_FOLDER, folder="staging",
                                  limits=False)
    session.commit()  # what was copied is recorded before anything is removed from the drop folder
    failed = False
    for path in taking:
        try:
            (folder / path).unlink()
        except OSError:
            failed = True
    for directory in sorted({posixpath.dirname(path) for path in taking if posixpath.dirname(path)}, reverse=True):
        try:
            (folder / directory).rmdir()  # only when it is empty
        except OSError:
            pass
    if failed and watcher is not None:
        watcher.source_stuck(entry)
    return arrival


__all__ = ["Entry", "SETTLE_SECONDS", "Watcher", "kind_of", "take_in"]
