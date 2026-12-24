"""The data directory: where it is, and how its files are made (ADR 0004, ADR 0006, spec 4.2).

One directory holds everything the library keeps for itself: the database, ``config.toml`` and the session key. It is
found from ``LIBRARYASSEMBLER_HOME`` and from nothing else; nothing else about the library is decided by an
environment variable. Everything in it is created for its owner alone (a directory 0700, a file 0600), because it
holds secrets in plain text (ADR 0006).
"""
from __future__ import annotations

import os
from pathlib import Path

CONFIG_NAME = "config.toml"
DATABASE_NAME = "libraryassembler.db"
KEY_NAME = "session.key"

#: Owner only. A directory the owner can enter, a file the owner can read and write.
PRIVATE_DIRECTORY = 0o700
PRIVATE_FILE = 0o600


def data_dir() -> Path:
    """The data directory: ``LIBRARYASSEMBLER_HOME``, else a per-user default under the XDG data home (ADR 0004)."""
    raw_home = os.getenv("LIBRARYASSEMBLER_HOME")
    if raw_home:
        return Path(raw_home).expanduser()
    state_home = os.getenv("XDG_DATA_HOME")
    base = Path(state_home).expanduser() if state_home else Path.home() / ".local" / "share"
    return base / "libraryassembler"


def ensure_data_dir(home: Path) -> Path:
    """Make the data directory, and the folders above it, if there is none. A directory that exists is left as it is
    (``permissions.problems`` says if it is too open)."""
    if not home.exists():
        home.parent.mkdir(parents=True, exist_ok=True)
        home.mkdir(mode=PRIVATE_DIRECTORY)
        home.chmod(PRIVATE_DIRECTORY)  # mkdir's mode is cut by the umask; this is not
    return home


def write_new_file(path: Path, text: str) -> bool:
    """Write ``text`` to a file that must not exist yet, owner-only from its first byte. ``False`` if it was there.

    The file is made with 0600 and never with the umask's idea of it, so there is no moment when it is readable by
    others. An existing file is never touched.
    """
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    return True


__all__ = ["CONFIG_NAME", "DATABASE_NAME", "KEY_NAME", "PRIVATE_DIRECTORY", "PRIVATE_FILE", "data_dir",
           "ensure_data_dir", "write_new_file"]
