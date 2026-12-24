"""Passwords: argon2id hashes, the length rule and the list of common passwords (spec 4.1, #86).

A password is at least 12 characters, with no composition rules and no expiry, and is refused if it is on the bundled
list of common passwords (``data/``). The list is read from the package and nothing derived from a password is ever
sent anywhere. Hashes are argon2id through ``argon2-cffi`` with its defaults (the RFC 9106 low-memory profile); a
hash made under older settings is replaced the next time its owner signs in.

Passwords are compared in Unicode NFKC, so the same password typed on two devices that compose an accent differently
is the same password.
"""
from __future__ import annotations

import unicodedata
from functools import lru_cache
# nosemgrep: python.lang.compatibility.python37.python37-compatibility-importlib2
from importlib import resources  # importlib.resources is in the standard library; the project needs Python 3.11

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from flask import current_app, has_app_context

from ..refusal import Refusal

#: At least this many characters (spec 4.1).
MIN_LENGTH = 12

#: The cost of a hash. ``None`` is the library's own defaults, which is what a household runs. A test can lower it
#: through ``app.config["PASSWORD_HASH_PARAMS"]`` to keep a suite that makes hundreds of members fast.
PARAMS_KEY = "PASSWORD_HASH_PARAMS"


def normalise(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


@lru_cache(maxsize=8)
def _hasher_for(params: tuple[tuple[str, int], ...]) -> PasswordHasher:
    return PasswordHasher(**dict(params))


def hasher() -> PasswordHasher:
    """The argon2id hasher of this application."""
    params = current_app.config.get(PARAMS_KEY) if has_app_context() else None
    return _hasher_for(tuple(sorted((params or {}).items())))


@lru_cache(maxsize=1)
def _common() -> frozenset[str]:
    text = resources.files("libraryassembler.members").joinpath("data/common-passwords.txt").read_text("utf-8")
    return frozenset(line.casefold() for line in text.splitlines() if line)


def is_common(password: str) -> bool:
    """Whether the password is on the bundled list of common passwords, in any letter case."""
    return normalise(password).casefold() in _common()


def check(password: str) -> None:
    """Refuse a password that is too short or too common, with the reason that says which."""
    password = normalise(password)
    if len(password) < MIN_LENGTH:
        raise Refusal("password_too_short", {"minimum": MIN_LENGTH})
    if password.casefold() in _common():
        raise Refusal("password_too_common")


def hash_password(password: str) -> str:
    """The argon2id hash of a password that has passed ``check``."""
    return hasher().hash(normalise(password))


def hash_new(password: str) -> str:
    """Check a new password against the rules and hash it. This is what setup, resets and changes call."""
    check(password)
    return hash_password(password)


def verify(password_hash: str | None, password: str) -> bool:
    """Whether the password is the one the hash was made from. A missing or damaged hash never matches."""
    if not password_hash:
        return False
    try:
        return hasher().verify(password_hash, normalise(password))
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return hasher().check_needs_rehash(password_hash)


def verify_nothing(password: str) -> None:
    """Spend the time a real check takes, for a name nobody has, so that a refusal does not say whether it exists."""
    verify(_dummy_hash(), password)


@lru_cache(maxsize=8)
def _dummy_hash_for(key: tuple[tuple[str, int], ...]) -> str:
    return _hasher_for(key).hash("a password nobody has chosen")


def _dummy_hash() -> str:
    params = current_app.config.get(PARAMS_KEY) if has_app_context() else None
    return _dummy_hash_for(tuple(sorted((params or {}).items())))


__all__ = ["MIN_LENGTH", "PARAMS_KEY", "check", "hash_new", "hash_password", "hasher", "is_common", "needs_rehash",
           "normalise", "verify", "verify_nothing"]
