"""Signing in: finding the member a name and password belong to (spec 4.1, #86, #87).

A service the sign-in page and, later, the command line call. It says only that the name or password is not right,
never which, and it spends the same time on a name nobody has as on one somebody has. Repeated failures are slowed per
account and per client address (``throttle.py``): while a delay runs, an attempt is refused without the password being
looked at, and does not count as another failure.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from ..refusal import Refusal
from . import passwords, service, throttle
from .models import Member, name_key


def _subjects(name: str, address: str) -> list[throttle.Subject]:
    return [(throttle.SIGN_IN_ACCOUNT, name_key(service.normalise_name(name))),
            (throttle.SIGN_IN_ADDRESS, address)]


def sign_in(session: Session, name: str, password: str, *, address: str = "unknown",
            now: datetime | None = None) -> Member:
    """The member this name and password belong to, or the refusal ``sign_in_refused``.

    ``address`` is the client's address (``proxies.client_address``). A wrong password counts against the account
    and the address; a right one clears the account's count and leaves the address's alone.
    """
    subjects = _subjects(name, address)
    throttle.guard(session, subjects, now)
    member = service.find(session, name)
    if member is None:
        passwords.verify_nothing(password)
    elif passwords.verify(member.password_hash, password):
        throttle.clear(session, subjects[0])
        if passwords.needs_rehash(member.password_hash):
            member.password_hash = passwords.hash_password(password)
        return member
    throttle.fail(session, subjects, now)
    raise Refusal("sign_in_refused")


__all__ = ["sign_in"]
