"""Slowing repeated failures, per account and per client address (spec 4.1 and section 8, #87).

After 5 failures the next attempt must wait 1 second, after 6 failures 2 seconds, then 4, 8 and so on, never more than
15 minutes. Failures are counted separately for each **subject**: a sign-in name (the account), and the client address.
An attempt made while a delay is running is refused at once without looking at the password, and does not count as a
failure, so somebody holding a key down cannot keep another person's account locked. A count is forgotten after 15
quiet minutes past the end of its delay.

Sign-ins use it for the account and the address, and so do failed API keys, for the address only, under a scope of
their own: a script with a stale key must not lock the household out of the sign-in page.

The counts are in the database, not in memory, so a restart does not give an attacker a clean slate (spec rule 1).
A refusal does not write anything by itself; the failure is recorded first and the refusal raised after, and the
request's session is committed when a refusal has been handled (``refusal.py``).
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import String, UniqueConstraint, delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..database import Base, UTCDateTime
from ..refusal import Refusal

#: Failures that cost nothing; the fifth one starts the delay (spec section 8).
FREE_FAILURES = 4
FIRST_DELAY = 1
LONGEST_DELAY = 15 * 60
#: A count is forgotten this long after the delay it caused has ended; a row is dropped a day after its last failure.
FORGET_AFTER = timedelta(minutes=15)
KEEP_ROWS = timedelta(days=1)

#: What is being counted. A subject is one of these and a key (a name, an address).
SIGN_IN_ACCOUNT = "sign_in_account"
SIGN_IN_ADDRESS = "sign_in_address"
API_ADDRESS = "api_address"

Subject = tuple[str, str]
_KEY_LENGTH = 200


class FailedAttempts(Base):
    __tablename__ = "failed_attempts"
    __table_args__ = (UniqueConstraint("scope", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(20))
    key: Mapped[str] = mapped_column(String(_KEY_LENGTH))
    failures: Mapped[int]
    last_failure_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)


def delay(failures: int) -> int:
    """Seconds an attempt must wait after this many failures: none up to 4, then 1, 2, 4 ... up to 15 minutes."""
    if failures <= FREE_FAILURES:
        return 0
    return min(FIRST_DELAY * 2 ** (failures - FREE_FAILURES - 1), LONGEST_DELAY)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _subject(subject: Subject) -> Subject:
    return subject[0], subject[1][:_KEY_LENGTH]


def _row(session: Session, subject: Subject) -> FailedAttempts | None:
    scope, key = _subject(subject)
    # Always the database's row, never a copy this session read earlier (a stale one would be counted from).
    return session.scalars(select(FailedAttempts).where(FailedAttempts.scope == scope, FailedAttempts.key == key)
                           .execution_options(populate_existing=True)).first()


def _open_at(row: FailedAttempts) -> datetime:
    return row.last_failure_at + timedelta(seconds=delay(row.failures))


def wait(session: Session, subject: Subject, now: datetime | None = None) -> int:
    """Whole seconds this subject must still wait before it may try again; 0 when it may try now."""
    row = _row(session, subject)
    now = now or _now()
    if row is None:
        return 0
    remaining = (_open_at(row) - now).total_seconds()
    return max(0, math.ceil(remaining))


def guard(session: Session, subjects: Iterable[Subject], now: datetime | None = None) -> None:
    """Refuse, with ``attempts_slowed`` and how long to wait, if any subject is still being slowed."""
    now = now or _now()
    longest = max((wait(session, subject, now) for subject in subjects), default=0)
    if longest:
        raise Refusal("attempts_slowed", {"retry_after": longest})


def fail(session: Session, subjects: Iterable[Subject], now: datetime | None = None) -> None:
    """Count a failed attempt against every subject. A count forgotten by now starts again from one.

    The count goes up **in the database** (``failures = failures + 1``), not from the number this request happened to
    read: two wrong guesses handled at the same moment would otherwise both write the same total and one would be lost
    (#258).
    """
    now = now or _now()
    for subject in subjects:
        row = _row(session, subject)
        if row is None:
            row = _insert(session, subject, now)
        forgotten = now - _open_at(row) > FORGET_AFTER
        if forgotten:
            # Only a count nobody has added to since it was read is reset; the guard keeps a concurrent failure.
            session.execute(update(FailedAttempts).where(FailedAttempts.id == row.id,
                                                         FailedAttempts.last_failure_at == row.last_failure_at)
                            .values(failures=0, last_failure_at=now).execution_options(synchronize_session=False))
        session.execute(update(FailedAttempts).where(FailedAttempts.id == row.id)
                        .values(failures=FailedAttempts.failures + 1, last_failure_at=now)
                        .execution_options(synchronize_session=False))
        session.expire(row)
    session.execute(delete(FailedAttempts).where(FailedAttempts.last_failure_at < now - KEEP_ROWS))
    session.flush()


def _insert(session: Session, subject: Subject, now: datetime) -> FailedAttempts:
    """A new row for a subject. Two requests failing together may both try; the loser reads the winner's row."""
    scope, key = _subject(subject)
    try:
        with session.begin_nested():
            row = FailedAttempts(scope=scope, key=key, failures=0, last_failure_at=now)
            session.add(row)
            session.flush()
            return row
    except IntegrityError:
        return _row(session, subject)  # type: ignore[return-value]


def clear(session: Session, subject: Subject) -> None:
    """Forget a subject's failures: the account after a good sign-in. An address is never cleared this way, so one
    good account cannot be used to wipe the slate while guessing at others."""
    scope, key = _subject(subject)
    session.execute(delete(FailedAttempts).where(FailedAttempts.scope == scope, FailedAttempts.key == key))


__all__ = ["API_ADDRESS", "FailedAttempts", "FORGET_AFTER", "FREE_FAILURES", "LONGEST_DELAY", "SIGN_IN_ACCOUNT",
           "SIGN_IN_ADDRESS", "Subject", "clear", "delay", "fail", "guard", "wait"]
