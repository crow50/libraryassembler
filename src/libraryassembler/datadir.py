"""The data directory: where it is, and how its files are made (ADR 0004, ADR 0006, spec 4.2).

One directory holds everything the library keeps for itself: the database, ``config.toml`` and the session key. It is
found from ``LIBRARYASSEMBLER_HOME`` and from nothing else; nothing else about the library is decided by an
environment variable. Everything in it is created for its owner alone (a directory 0700, a file 0600), because it
holds secrets in plain text (ADR 0006).
"""
from __future__ import annotations

import os
import secrets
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


#: A signing key is at least this many characters; ``secrets.token_urlsafe(48)`` makes 64.
MIN_KEY_LENGTH = 32


class KeyFileError(Exception):
    """The session key file cannot be used. The message names the file."""


def session_key(home: Path) -> str:
    """The session signing key: read from ``session.key`` in the data directory, made once if there is none.

    A key that lives in a file survives a restart, so a restart no longer signs everyone out (ADR 0006). The file is
    made owner-only, and never rewritten. Two processes starting at once settle on whichever file got there first.
    """
    path = home / KEY_NAME
    write_new_file(path, secrets.token_urlsafe(48) + "\n")
    try:
        key = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as error:
        raise KeyFileError(f"{path} cannot be read: {error}") from error
    if len(key) < MIN_KEY_LENGTH:
        raise KeyFileError(f"{path} does not hold a usable key (it is empty or shorter than {MIN_KEY_LENGTH} "
                           "characters). Delete it and the library makes a new one; everybody is signed out once.")
    return key


def mode_of(path: Path) -> int | None:
    """The permission bits of a file or directory, or ``None`` if it is not there."""
    try:
        return path.stat().st_mode & 0o777
    except OSError:
        return None


def permission_problems(home: Path, database_url: str | None = None) -> list[str]:
    """What in the data directory is readable by anybody but its owner, each as a sentence saying what to do.

    The data directory holds secrets in plain text (ADR 0006), so a group- or world-readable directory, database,
    ``config.toml`` or key file is a warning at every start and on the System page. Nothing here changes a mode: that
    is the household's to do.
    """
    candidates = [(home, "directory"), (home / CONFIG_NAME, "file"), (home / KEY_NAME, "file")]
    if database_url:
        from sqlalchemy.engine import make_url

        url = make_url(database_url)
        if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
            candidates.append((Path(url.database), "file"))
    problems = []
    for path, kind in candidates:
        mode = mode_of(path)
        if mode is not None and mode & 0o077:
            fix = "700" if kind == "directory" else "600"
            problems.append(f"{path} can be read by other users (mode {mode:03o}); it holds secrets in plain text, "
                            f"so run: chmod {fix} {path}")
    return problems


__all__ = [
    "CONFIG_NAME", "DATABASE_NAME", "KEY_NAME", "KeyFileError", "MIN_KEY_LENGTH", "PRIVATE_DIRECTORY", "PRIVATE_FILE",
    "data_dir", "ensure_data_dir", "mode_of", "permission_problems", "session_key", "write_new_file",
]
