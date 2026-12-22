"""Sessions: who is signed in on this browser, and when that stops (spec 4.1, #86).

A session is a signed cookie holding the member's id, the **session counter** the member had when they signed in,
when they signed in and whether they asked to be remembered. Each request looks the member up again and refuses the
session if the member is gone or their counter has moved on, which is how a reset, a password change, removal or
"sign out everywhere" ends every session at once: raising the counter voids the older ones.

Remember-me keeps a session 30 days; without it the cookie ends with the browser, and the server also stops
honouring it after a day (``SHORT_SESSION``), because a browser may keep a session cookie far longer than it should.
The API never reads this cookie (spec 4.15).
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from flask import session
from sqlalchemy.orm import Session

from .models import Member

REMEMBER = timedelta(days=30)
#: How long a session lasts when the member did not ask to be remembered (PROPOSED: the spec gives no figure).
SHORT_SESSION = timedelta(hours=24)

_KEY = "member"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def start(member: Member, *, remember: bool, now: datetime | None = None) -> None:
    """Sign the member in on this browser. A fresh form token is made, so none from before sign-in carries over."""
    session.pop("csrf_token", None)
    session[_KEY] = {"id": member.id, "counter": member.session_counter, "issued": (now or _now()).timestamp(),
                     "remember": bool(remember)}
    session.permanent = bool(remember)


def renew(member: Member) -> None:
    """Keep this browser signed in after the member's counter was raised on purpose (they changed their password or
    signed out everywhere): every other session is void, this one carries on."""
    held = session.get(_KEY)
    if held is not None:
        session[_KEY] = {**held, "counter": member.session_counter}


def end() -> None:
    """Sign out on this browser."""
    session.pop(_KEY, None)
    session.pop("csrf_token", None)
    session.permanent = False


def load(db: Session, now: datetime | None = None) -> Member | None:
    """The member this request is signed in as, or ``None``. A session that no longer holds is dropped."""
    held = session.get(_KEY)
    if not held:
        return None
    member = _valid(db, held, now or _now())
    if member is None:
        session.pop(_KEY, None)
    return member


def _valid(db: Session, held: Any, now: datetime) -> Member | None:
    try:
        member_id, counter = int(held["id"]), int(held["counter"])
        issued = datetime.fromtimestamp(float(held["issued"]), timezone.utc)
        remember = bool(held["remember"])
    except (KeyError, TypeError, ValueError):
        return None
    if now - issued > (REMEMBER if remember else SHORT_SESSION):
        return None
    member = db.get(Member, member_id)
    if member is None or member.removed_at is not None or member.session_counter != counter:
        return None
    return member


def public(view: Callable) -> Callable:
    """Mark a view that needs no sign-in: the sign-in page itself, the first-run setup, the health check."""
    view.public = True  # type: ignore[attr-defined]
    return view


def is_public(view: Callable | None) -> bool:
    return bool(getattr(view, "public", False))


def safe_next(target: str | None) -> str:
    """Where to go after signing in: a path inside this application, else the home page. Never another host."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    if any(ord(character) < 32 for character in target) or urlsplit(target).netloc:
        return "/"
    return target


__all__ = ["REMEMBER", "SHORT_SESSION", "end", "is_public", "load", "public", "renew", "safe_next", "start"]
