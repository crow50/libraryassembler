"""Splitting an arrival into copies (spec 4.8, #144): pure, so it is tested without a disk.

* An ebook file is one copy.
* An audiobook in a single file (m4b, m4a) is one copy.
* The part files of an audiobook (mp3 and its kin) in one folder are one copy, in natural order.
* A folder holding several books splits by subfolder: every folder is split by itself.
* Anything ambiguous goes to review instead of being guessed: here, a folder that mixes a single-file audiobook with
  loose parts.

Files that are not parts ride along or are read and dropped: a cover image, ``.cue``, ``.nfo`` and ``.txt`` stay with
the one copy of their folder (with more than one copy in a folder they would belong to none, so they are left behind),
and ``.opf`` and ``.json`` are evidence.
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

from ..library.kinds import MediaKind
from .models import FileRole

EXTRA_FORMATS = frozenset({"jpg", "jpeg", "png", "cue", "nfo", "txt"})
EVIDENCE_FORMATS = frozenset({"opf", "json"})
#: Audiobook formats that are one file for the whole book. The rest are parts of a book spread over many files.
SINGLE_FILE_AUDIO = frozenset({"m4b", "m4a"})


def extension(path: str) -> str:
    return posixpath.splitext(path)[1].lstrip(".").lower()


def natural_key(path: str) -> list:
    """Sort 'part 2' before 'part 10': digits compare as numbers."""
    return [int(piece) if piece.isdigit() else piece.casefold() for piece in re.split(r"(\d+)", path)]


@dataclass(frozen=True, slots=True)
class Group:
    """One copy to be made: its label, its files in order with their roles, and whether it needs a person."""

    label: str
    format: str
    files: list[tuple[str, FileRole]] = field(default_factory=list)
    ambiguous: str | None = None  # why a person has to look at it, in words that finish "… because it …"


def split(kind: MediaKind, paths: list[str], formats: list[str]) -> list[Group]:
    """The copies in ``paths`` (relative, with "/"), for the formats the kind accepts."""
    folders: dict[str, list[str]] = {}
    for path in sorted(paths, key=natural_key):
        folders.setdefault(posixpath.dirname(path), []).append(path)
    groups: list[Group] = []
    for folder, members in folders.items():
        parts = [path for path in members if extension(path) in formats]
        others = [path for path in members if path not in parts]
        made: list[Group] = []
        if kind is MediaKind.BOOK:
            made = [Group(_stem(path), extension(path), [(path, FileRole.PART)]) for path in parts]
        else:
            singles = [path for path in parts if extension(path) in SINGLE_FILE_AUDIO]
            loose = [path for path in parts if extension(path) not in SINGLE_FILE_AUDIO]
            if singles and loose:
                label = posixpath.basename(folder) or _stem(parts[0])
                made = [Group(label, extension(singles[0]), [(path, FileRole.PART) for path in parts],
                              ambiguous="mixes a whole-book file with loose parts")]
            else:
                made = [Group(_stem(path), extension(path), [(path, FileRole.PART)]) for path in singles]
                if loose:
                    label = posixpath.basename(folder) or _stem(loose[0])
                    made.append(Group(label, extension(loose[0]), [(path, FileRole.PART) for path in loose]))
        if len(made) == 1:  # the folder's one copy takes its extras along
            made[0].files.extend((path, _role(path)) for path in others if _role(path) is not None)
        groups.extend(made)
    return groups


def _stem(path: str) -> str:
    return posixpath.splitext(posixpath.basename(path))[0]


def _role(path: str) -> FileRole | None:
    ext = extension(path)
    if ext in EXTRA_FORMATS:
        return FileRole.EXTRA
    if ext in EVIDENCE_FORMATS:
        return FileRole.EVIDENCE
    return None


__all__ = ["EVIDENCE_FORMATS", "EXTRA_FORMATS", "Group", "SINGLE_FILE_AUDIO", "extension", "natural_key", "split"]
