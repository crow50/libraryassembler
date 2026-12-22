"""Signing in: finding the member a name and password belong to (spec 4.1, #86).

A service the sign-in page and, later, the command line call. It says only that the name or password is not right,
never which, and it spends the same time on a name nobody has as on one somebody has.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..refusal import Refusal
from . import passwords, service
from .models import Member


def sign_in(session: Session, name: str, password: str) -> Member:
    """The member this name and password belong to, or the refusal ``sign_in_refused``."""
    member = service.find(session, name)
    if member is None:
        passwords.verify_nothing(password)
        raise Refusal("sign_in_refused")
    if not passwords.verify(member.password_hash, password):
        raise Refusal("sign_in_refused")
    if passwords.needs_rehash(member.password_hash):
        member.password_hash = passwords.hash_password(password)
    return member


__all__ = ["sign_in"]
