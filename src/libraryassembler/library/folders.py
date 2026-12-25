"""Browsing the server's own folders to choose a library root, and making one that does not exist (#168).

For admins only (the routes check it): it lists folder names, never files or what is in them. Hidden folders (a name
starting with a dot) are left out, a folder that cannot be read is an error and not a crash, and a new folder is a
single name inside an existing one, so nothing here can reach outside what the library process may already write.
"""
from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from ..refusal import Refusal
from . import roots
from .kinds import MediaKind

#: A folder with more subfolders than this shows the first of them and says there are more.
LIMIT = 500


@dataclass(frozen=True, slots=True)
class Listing:
    path: Path
    parent: Path | None
    folders: list[str]
    more: bool
    writable: bool


def start_path(session: Session, kind: MediaKind) -> Path:
    """Where browsing starts: the kind's root if it has one, else the home folder, else the top."""
    current = roots.root_for(session, kind)
    for candidate in (current, Path.home(), Path("/")):
        if candidate is not None and candidate.is_dir():
            return candidate
    return Path("/")


def listing(path_text: str) -> Listing:
    """The folders inside ``path_text`` (a full path), or ``Refusal`` (``folder_not_found``)."""
    path = Path(path_text or "/")
    if not path.is_absolute():
        raise Refusal("folder_not_found", {"path": str(path_text)[:200]})
    try:
        resolved = path.resolve(strict=True)
        names = sorted((entry.name for entry in os.scandir(resolved)
                        if entry.is_dir() and not entry.name.startswith(".")), key=str.casefold)
    except OSError as error:
        raise Refusal("folder_not_found", {"path": str(path)[:200]}) from error
    parent = resolved.parent if resolved != resolved.parent else None
    return Listing(resolved, parent, names[:LIMIT], len(names) > LIMIT, os.access(resolved, os.W_OK))


def create(parent_text: str, name: str) -> Path:
    """Make one folder called ``name`` inside ``parent_text``. ``Refusal`` for a bad name or a place it cannot be made.

    A folder that is already there is not an error: the person gets what they asked for.
    """
    parent = listing(parent_text).path
    clean = " ".join(unicodedata.normalize("NFC", name or "").split())
    if not clean:
        raise Refusal("folder_name_invalid", {"problem": "cannot be empty"})
    if "/" in clean or "\\" in clean or clean in (".", "..") or clean.startswith(".") or "\x00" in clean:
        raise Refusal("folder_name_invalid", {"problem": "must be one plain name, with no slash and no leading dot"})
    if len(clean.encode("utf-8")) > 200:
        raise Refusal("folder_name_invalid", {"problem": "cannot be longer than 200 bytes"})
    target = parent / clean
    try:
        target.mkdir(exist_ok=True)
    except OSError as error:
        raise Refusal("folder_not_creatable", {"path": str(target), "error": error.strerror or str(error)}) from error
    return target


__all__ = ["LIMIT", "Listing", "create", "listing", "start_path"]
