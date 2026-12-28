"""Library roots: one folder for each kind, validated, with a working folder inside (ADR 0007, spec 4.2, #121).

A **root** is the folder a kind of media is organized into. There is one for books and one for audiobooks, each a
household setting, with its ordered format list and its layout template (spec 4.9). Saving a root does two things:

1. **It checks the folder.** It must exist, the library must be able to write to it, and it must accept a hardlink,
   because torrents seed from a hardlink and organizing keeps one copy on disk (ADR 0007). A folder that fails any of
   the three is refused with the reason, and nothing is saved.
2. **It makes the working folder** ``.libraryassembler/`` inside it, with an empty ``.ignore`` and the subfolders for
   staging, uploads, leftovers and the recycle area. Moves into, out of and between them are then renames on one
   filesystem (ADR 0007), and reader apps are told to skip the folder.

Moving held files to another root, and relocation, go through the bulk preview (slice 11). Until copies exist there is
nothing to move, so a root may be changed freely; ``in_use`` is where the later slices say it may not.
"""
from __future__ import annotations

import errno
import os
import re
import secrets
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..refusal import Refusal
from ..settings import Setting, Type, registry, service
from .kinds import MediaKind

WORKING_FOLDER = ".libraryassembler"
IGNORE_FILE = ".ignore"
SUBFOLDERS = ("staging", "uploads", "leftovers", "recycle")

DEFAULT_FORMATS = {MediaKind.BOOK: ["epub", "azw3", "mobi", "pdf"], MediaKind.AUDIOBOOK: ["m4b", "mp3"]}
#: Spec 4.9: the folder an organized copy goes in, under the root. File names are not part of it.
DEFAULT_LAYOUT = "{Author}/{Title}"
TOKENS = ("Author", "Title", "Series", "SeriesPosition", "Year", "Narrator", "ASIN", "ISBN", "Format")
_TOKEN = re.compile(r"\{([^{}]*)\}")
_ILLEGAL = re.compile(r'[\\:*?"<>|]')
_FORMAT = re.compile(r"[a-z0-9]{1,10}")


def root_key(kind: MediaKind) -> str:
    return f"{kind.value}s_root"


def formats_key(kind: MediaKind) -> str:
    return f"{kind.value}s_formats"


def upgrade_key(kind: MediaKind) -> str:
    """The setting that turns on automatic upgrades for a kind (#264): off, or a format from its list."""
    return f"{kind.value}s_upgrade_until"


def layout_key(kind: MediaKind) -> str:
    return f"{kind.value}s_layout"


# --- the checks ---------------------------------------------------------------------------------------------------


def check_root(value: str) -> None:
    """Refuse a folder that is not a usable root: not a full path, not there, not writable, no hardlinks.

    The checks leave nothing behind: the two test files are removed whatever happens.
    """
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise Refusal("root_not_absolute", {"path": value})
    if not path.is_dir():
        raise Refusal("root_missing", {"path": str(path)})
    first = path / f".libraryassembler-test-{secrets.token_hex(6)}"
    second = path / f".libraryassembler-test-{secrets.token_hex(6)}"
    try:
        try:
            descriptor = os.open(first, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
        except OSError as error:
            raise Refusal("root_not_writable", {"path": str(path), "error": error.strerror or str(error)}) from error
        try:
            os.link(first, second)
        except OSError as error:
            if error.errno in (errno.EPERM, errno.ENOTSUP, errno.EXDEV, errno.EOPNOTSUPP, errno.EACCES, errno.EMLINK):
                raise Refusal("root_no_hardlink", {"path": str(path), "error": error.strerror or str(error)}) from error
            raise Refusal("root_not_writable", {"path": str(path), "error": error.strerror or str(error)}) from error
    finally:
        for leftover in (first, second):
            try:
                leftover.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass


def prepare_working_folder(value: str) -> Path:
    """Make ``.libraryassembler/`` in a root, with an empty ``.ignore`` and its subfolders. Safe to run again: what is
    there is kept, and an ``.ignore`` that exists is not touched."""
    working = Path(value).expanduser() / WORKING_FOLDER
    try:
        working.mkdir(exist_ok=True)
        for name in SUBFOLDERS:
            (working / name).mkdir(exist_ok=True)
        ignore = working / IGNORE_FILE
        if not ignore.exists():
            ignore.touch()
    except OSError as error:
        raise Refusal("root_not_writable", {"path": str(working.parent), "error": error.strerror or str(error)}) \
            from error
    return working


def working_folder(root: Path | str) -> Path:
    """The working folder of a root: where staging, uploads, leftovers and the recycle area are."""
    return Path(root).expanduser() / WORKING_FOLDER


def _overlap(first: Path, second: Path) -> bool:
    first, second = first.resolve(), second.resolve()
    return first == second or first in second.parents or second in first.parents


def check_roots_apart(session: Session, proposed: dict[str, Any]) -> None:
    """The two roots must be two folders, neither inside the other: each has a working folder of its own."""
    paths = {}
    for kind in MediaKind:
        key = root_key(kind)
        value = proposed[key] if key in proposed else service.get(session, key)
        if value:
            paths[kind] = Path(value).expanduser()
    if len(paths) == 2 and _overlap(paths[MediaKind.BOOK], paths[MediaKind.AUDIOBOOK]):
        if root_key(MediaKind.BOOK) in proposed or root_key(MediaKind.AUDIOBOOK) in proposed:
            raise Refusal("root_overlaps_other", {"path": str(paths[MediaKind.BOOK]),
                                                  "other": str(paths[MediaKind.AUDIOBOOK])})


def check_upgrade_until(session: Session, proposed: dict[str, Any]) -> None:
    """An "upgrade until" format has to be on that kind's own list (the one being saved, or the one in force)."""
    for kind in MediaKind:
        key = upgrade_key(kind)
        value = proposed.get(key) if key in proposed else None
        if not value:
            continue
        list_key = formats_key(kind)
        formats = proposed[list_key] if list_key in proposed else service.get(session, list_key)
        if value not in formats:
            allowed = ", ".join(formats)
            problem = f"must be one of the {kind.noun} formats ({allowed}) or empty"
            raise Refusal("setting_invalid", {"setting": f"{kind.label} upgrade until", "problem": problem})


def check_formats(value: list[str]) -> None:
    """An ordered format list: lower-case file endings, none twice."""
    for item in value:
        if not _FORMAT.fullmatch(item):
            raise Refusal("setting_invalid", {"setting": "Formats", "problem": f"has {item!r}, which is not a file "
                                              "ending such as epub or m4b (lower-case letters and digits)"})
    if len(set(value)) != len(value):
        raise Refusal("setting_invalid", {"setting": "Formats", "problem": "names a format twice"})


def check_layout(value: str) -> None:
    """A layout template: the folder under the root, from the tokens of spec 4.9, safe to make on any filesystem."""
    problem = layout_problem(value)
    if problem:
        raise Refusal("setting_invalid", {"setting": "Layout", "problem": problem})


def layout_problem(value: str) -> str | None:
    if value.startswith("/") or value.startswith("~"):
        return "must be a folder under the root, not a full path"
    leftover = _TOKEN.sub("", value)
    if "{" in leftover or "}" in leftover:
        return "has a brace that is not part of a {Token}"
    for token in _TOKEN.findall(value):
        if token not in TOKENS:
            return f"has {{{token}}}, which is not a token; the tokens are {', '.join('{' + t + '}' for t in TOKENS)}"
    segments = value.split("/")
    if any(segment.strip() in ("", ".", "..") for segment in segments):
        return "must not have an empty part, or . or .. in it"
    if _ILLEGAL.search(leftover):
        return "has a character that some filesystems refuse (one of \\ : * ? \" < > |)"
    if len(value) > 200:
        return "is longer than 200 characters"
    return None


def in_use(session: Session, kind: MediaKind) -> bool:
    """Whether copies are held in this kind's root. Slice 6 makes this true once there are any, and changing the root
    then goes through the bulk preview (slice 11). There are no copies yet."""
    return False


# --- the settings ----------------------------------------------------------------------------------------------


def _register() -> None:
    for kind in MediaKind:
        registry.register(
            Setting(root_key(kind), Type.TEXT, None, "library", f"{kind.label} root",
                    f"The folder {kind.noun}s are organized into, as a full path. The library must be able to write "
                    "there and make hardlinks in it. It makes a hidden .libraryassembler folder inside for its own "
                    "work. Leave empty until you want this kind in the library.",
                    nullable=True, check=check_root, prepare=prepare_working_folder),
            Setting(formats_key(kind), Type.LIST, list(DEFAULT_FORMATS[kind]), "library", f"{kind.label} formats",
                    "One format a line, best first. A copy in a format higher in the list is better than one lower "
                    "down; one that is not listed ranks below every listed one.", check=check_formats),
            Setting(upgrade_key(kind), Type.TEXT, None, "library", f"{kind.label} upgrade until",
                    "Off when empty, which is how it starts. Otherwise a format from the list above: a copy in a "
                    "format lower on the list than this is searched for again, on the usual schedule, and replaced by "
                    "a release in a higher-ranked format (the old copy goes to the recycle area, where it can be "
                    "restored). Searching stops once a copy at or above this format is held. Only the format counts "
                    "as better.",
                    nullable=True),
            Setting(layout_key(kind), Type.TEXT, DEFAULT_LAYOUT, "library", f"{kind.label} layout",
                    "The folder under the root a copy is organized into, from the tokens "
                    + ", ".join("{" + token + "}" for token in TOKENS) + ". Changing it later moves files, so it "
                    "goes through a preview.", check=check_layout),
        )
    registry.register_validator(check_roots_apart)
    registry.register_validator(check_upgrade_until)


_register()


# --- reading ------------------------------------------------------------------------------------------------------


def root_for(session: Session, kind: MediaKind) -> Path | None:
    """The root of a kind, or ``None`` when it is not set up."""
    value = service.get(session, root_key(kind))
    return Path(value) if value else None


def formats_for(session: Session, kind: MediaKind) -> list[str]:
    return list(service.get(session, formats_key(kind)))


def layout_for(session: Session, kind: MediaKind) -> str:
    return service.get(session, layout_key(kind))


def status(session: Session) -> dict[MediaKind, Path | None]:
    """Each kind with its root, or ``None`` where it is not set up."""
    return {kind: root_for(session, kind) for kind in MediaKind}


__all__ = ["DEFAULT_FORMATS", "DEFAULT_LAYOUT", "IGNORE_FILE", "SUBFOLDERS", "TOKENS", "WORKING_FOLDER",
           "check_formats", "check_layout", "check_root", "check_roots_apart",
           "check_upgrade_until", "upgrade_key", "formats_for", "formats_key",
           "in_use", "layout_for", "layout_key", "layout_problem", "prepare_working_folder", "root_for", "root_key",
           "status", "working_folder"]
