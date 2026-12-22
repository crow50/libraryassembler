"""Per-member API keys and what authenticates with them (spec 4.15, ADR 0009, docs/api.md, #91).

A key is ``la_`` + an 8-character key id + ``_`` + 32 random bytes as URL-safe base64 (43 characters). Only the key id
and a SHA-256 hash of the random part are stored; the key is shown once, when it is made, and never again. A key is
found by its id and its hash compared with ``hmac.compare_digest``. No slow password hash and no pepper: 32 random bytes
cannot be guessed, so there is nothing for a slow hash to protect.

A key acts with its member's role *at the moment of use*, and carries a scope: a read-only key may only read. It is
voided when its member is removed or an admin resets their password. A key that is wrong, revoked or expired is
counted against the client address (``throttle.API_ADDRESS``), so a script with a stale key is slowed and cannot guess.

What an activity through a key records is the member as the one answerable and the key's label as a software agent
acting for them, with the key's id and never the key (``provenance/recording.py``).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..database import Base, UTCDateTime
from ..provenance import Entity, recording
from ..provenance.recording import Actor, ApiKey, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import throttle
from .models import Member
from .roles import Area, Role, may

if TYPE_CHECKING:  # pragma: no cover
    from .service import Acting

PREFIX = "la_"
KEY_ID_LENGTH = 8
SECRET_BYTES = 32
_KEY = re.compile(r"la_([A-Za-z0-9]{8})_([A-Za-z0-9_-]{43})")
_ID_ALPHABET = string.ascii_letters + string.digits
LABEL_LENGTH = 100
#: ``last_used_at`` is written at most this often per key, so a busy script does not make a write of every call.
LAST_USED_GRANULARITY = timedelta(seconds=60)
#: A key not used for this long is flagged on the account page (docs/api.md).
STALE_AFTER = timedelta(days=90)
#: How long a new key waits on the account page for its one showing.
REVEAL_FOR = 300
REVEALS_KEY = "libraryassembler_key_reveals"


class Scope(StrEnum):
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"

    @property
    def words(self) -> str:
        """How a sentence says it: read-only, read-write."""
        return self.value.replace("_", "-")


#: The choices at creation (docs/api.md): read-only is the default, and never expires is the default.
EXPIRIES: dict[str, timedelta | None] = {
    "30d": timedelta(days=30), "90d": timedelta(days=90), "1y": timedelta(days=365), "never": None,
}
DEFAULT_SCOPE = Scope.READ_ONLY
DEFAULT_EXPIRY = "never"
#: What a read-only key may do: read. A change needs a read-write key.
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class StoredKey(Base):
    """A key as the database holds it: who it is for, what it may do, and the hash of its secret. Not the key."""

    __tablename__ = "api_key"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), index=True)
    #: The 8 characters after ``la_``, kept in clear and shown on screens to tell keys apart.
    key_id: Mapped[str] = mapped_column(String(KEY_ID_LENGTH), unique=True)
    label: Mapped[str] = mapped_column(String(LABEL_LENGTH))
    scope: Mapped[str] = mapped_column(String(12))
    #: SHA-256 of the random part, as 64 hex characters.
    secret_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class NoSuchKey(LookupError):
    """There is no such key, or it is not one this member may see."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def make_key() -> tuple[str, str, str]:
    """A new key: the whole key, its id and the hash of its secret. The key is the only copy there will be."""
    key_id = "".join(secrets.choice(_ID_ALPHABET) for _ in range(KEY_ID_LENGTH))
    secret = secrets.token_urlsafe(SECRET_BYTES)
    return f"{PREFIX}{key_id}_{secret}", key_id, _hash(secret)


@dataclass(frozen=True, slots=True)
class KeyInfo:
    """A key as a page shows it: never the key, never its hash."""

    pk: int
    key_id: str
    label: str
    scope: Scope
    member_id: int
    member_name: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    state: str  # active, expired or revoked
    stale: bool  # active, and unused for 90 days


def _info(row: StoredKey, member: Member, now: datetime) -> KeyInfo:
    state = "revoked" if row.revoked_at else "expired" if row.expires_at and row.expires_at <= now else "active"
    stale = state == "active" and (row.last_used_at or row.created_at) + STALE_AFTER <= now
    return KeyInfo(row.id, row.key_id, row.label, Scope(row.scope), member.id, member.name, row.created_at,
                   row.expires_at, row.last_used_at, row.revoked_at, state, stale)


# --- making and revoking ------------------------------------------------------------------------------------------


def clean_label(label: str) -> str:
    cleaned = unicodedata.normalize("NFC", label or "").strip()
    if not cleaned:
        raise Refusal("api_key_label_invalid", {"problem": "cannot be empty"})
    if len(cleaned) > LABEL_LENGTH:
        raise Refusal("api_key_label_invalid", {"problem": f"cannot be longer than {LABEL_LENGTH} characters"})
    if any(unicodedata.category(character).startswith("C") for character in cleaned):
        raise Refusal("api_key_label_invalid", {"problem": "cannot hold control or invisible characters"})
    return cleaned


def create_key(session: Session, acting: Acting, *, label: str, scope: str = DEFAULT_SCOPE.value,
               expiry: str = DEFAULT_EXPIRY, now: datetime | None = None) -> tuple[KeyInfo, str]:
    """Make a key for the signed-in member. Returns what to show and the key itself, which is shown once."""
    if acting.member_id is None:
        raise ValueError("a key is made for a signed-in member")
    label = clean_label(label)
    try:
        scope_choice = Scope(scope)
    except ValueError:
        raise Refusal("api_key_choice_invalid", {"field": "scope"}) from None
    if expiry not in EXPIRIES:
        raise Refusal("api_key_choice_invalid", {"field": "expiry"})
    when = now or _now()
    member = session.get(Member, acting.member_id)
    key, key_id, secret_hash = make_key()
    while session.scalars(select(StoredKey.id).where(StoredKey.key_id == key_id)).first() is not None:
        key, key_id, secret_hash = make_key()  # a clash of 8 characters is rare, and costs only another go
    lifetime = EXPIRIES[expiry]
    row = StoredKey(member_id=member.id, key_id=key_id, label=label, scope=scope_choice.value,
                    secret_hash=secret_hash, created_at=when, expires_at=when + lifetime if lifetime else None)
    session.add(row)
    session.flush()
    _record(session, acting.actor, acting.through, ActivityKind.API_KEY_CREATED, row, previous=None, when=when)
    return _info(row, member, when), key


def revoke_key(session: Session, acting: Acting, pk: int, *, now: datetime | None = None) -> KeyInfo:
    """Revoke a key. A member revokes their own; an admin may revoke anybody's. Revoking again changes nothing."""
    when = now or _now()
    row = session.get(StoredKey, pk)
    member = session.get(Member, row.member_id) if row else None
    if row is None or (row.member_id != acting.member_id and not may(acting.role, Area.MEMBERS)):
        raise NoSuchKey(f"there is no key {pk}")
    if row.revoked_at is None:
        _revoke(session, acting.actor, acting.through, row, when)
    return _info(row, member, when)


def void_member_keys(session: Session, actor: Actor, through, member_id: int, when: datetime) -> int:
    """Revoke every key a member has: their removal, or an admin's reset of their password. Returns how many."""
    rows = session.scalars(select(StoredKey).where(StoredKey.member_id == member_id,
                                                   StoredKey.revoked_at.is_(None))).all()
    for row in rows:
        _revoke(session, actor, through, row, when)
    return len(rows)


def _revoke(session: Session, actor: Actor, through, row: StoredKey, when: datetime) -> None:
    previous = _latest_entity(session, row.key_id)
    row.revoked_at = when
    session.flush()
    _record(session, actor, through, ActivityKind.API_KEY_REVOKED, row, previous=previous, when=when)


def _latest_entity(session: Session, key_id: str) -> Entity | None:
    return session.scalars(select(Entity).where(Entity.kind == EntityKind.API_KEY.value, Entity.subject_id == key_id)
                           .order_by(Entity.id.desc())).first()


def _record(session: Session, actor: Actor, through, kind: ActivityKind, row: StoredKey, *, previous: Entity | None,
            when: datetime) -> None:
    """Record a key being made or revoked. The key's id and label, its scope and expiry; never the key."""
    attributes = {"key_id": row.key_id, "label": row.label, "scope": row.scope,
                  "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                  "revoked": row.revoked_at is not None}
    recording.record(
        session, kind, actor, through=through, outcome=ActivityOutcome.SUCCEEDED,
        used=[previous] if previous else [],
        generated=[NewEntity(EntityKind.API_KEY, subject_id=row.key_id, attributes=attributes,
                             derived_from=[previous] if previous else [])],
        now=when,
    )


# --- reading ------------------------------------------------------------------------------------------------------


def keys_of(session: Session, member_id: int, now: datetime | None = None) -> list[KeyInfo]:
    """A member's own keys, newest first."""
    now = now or _now()
    member = session.get(Member, member_id)
    rows = session.scalars(select(StoredKey).where(StoredKey.member_id == member_id)
                           .order_by(StoredKey.created_at.desc(), StoredKey.id.desc())).all()
    return [_info(row, member, now) for row in rows]


def all_keys(session: Session, acting: Acting, now: datetime | None = None) -> list[KeyInfo]:
    """Every member's keys, for an admin: label, scope, last used and expiry, never the key."""
    from .roles import require

    require(acting.role, Area.MEMBERS)
    now = now or _now()
    rows = session.execute(select(StoredKey, Member).join(Member, Member.id == StoredKey.member_id)
                           .order_by(Member.name_key, StoredKey.created_at.desc(), StoredKey.id.desc())).all()
    return [_info(row, member, now) for row, member in rows]


# --- using a key -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Authenticated:
    """Who a call is made as: the member, as they are now, and the key it came through."""

    member: Member
    key_id: str
    label: str
    scope: Scope
    expires_at: datetime | None

    @property
    def role(self) -> Role:
        return Role(self.member.role)

    @property
    def recorded_key(self) -> ApiKey:
        return ApiKey(self.key_id, self.label)


def bearer_key(authorization: str | None) -> str | None:
    """The key in an ``Authorization: Bearer`` header, or ``None`` when there is no bearer credential at all."""
    if not authorization:
        return None
    scheme, _, value = authorization.strip().partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def authenticate(session: Session, authorization: str | None, address: str, now: datetime | None = None
                 ) -> Authenticated:
    """The member and key an API call is made with, or the refusal that says why not.

    No credential at all is ``api_key_missing`` and costs nothing. A key that is not recognised, or is revoked or
    expired, is counted against the client address: while its delay runs, every attempt from that address is refused
    with ``attempts_slowed`` before any key is looked at.
    """
    now = now or _now()
    presented = bearer_key(authorization)
    if presented is None:
        raise Refusal("api_key_missing")
    subject = (throttle.API_ADDRESS, address)
    throttle.guard(session, [subject], now)
    found = _KEY.fullmatch(presented)
    row = session.scalars(select(StoredKey).where(StoredKey.key_id == found.group(1))).first() if found else None
    candidate = _hash(found.group(2)) if found else _hash("x")
    stored = row.secret_hash if row else _hash("y")
    if row is None or not hmac.compare_digest(stored, candidate):
        throttle.fail(session, [subject], now)
        raise Refusal("api_key_invalid")
    if row.revoked_at is not None:
        throttle.fail(session, [subject], now)
        raise Refusal("api_key_revoked", {"key_id": row.key_id, "revoked_at": row.revoked_at})
    if row.expires_at is not None and row.expires_at <= now:
        throttle.fail(session, [subject], now)
        raise Refusal("api_key_expired", {"key_id": row.key_id, "expired_at": row.expires_at})
    member = session.get(Member, row.member_id)
    if member is None or member.removed_at is not None:  # voided with the member, so only a restore gets here
        throttle.fail(session, [subject], now)
        raise Refusal("api_key_revoked", {"key_id": row.key_id, "revoked_at": member.removed_at if member else now})
    if row.last_used_at is None or now - row.last_used_at >= LAST_USED_GRANULARITY:
        row.last_used_at = now
    return Authenticated(member, row.key_id, row.label, Scope(row.scope), row.expires_at)


def require_scope(auth: Authenticated, method: str) -> None:
    """Refuse a change by a read-only key with ``api_scope_too_small``. Reading is open to either scope."""
    if method.upper() not in READ_METHODS and auth.scope is not Scope.READ_WRITE:
        raise Refusal("api_scope_too_small", {"key_id": auth.key_id, "scope": auth.scope.words,
                                              "required": Scope.READ_WRITE.words})


# --- showing a new key once ----------------------------------------------------------------------------------


class Reveals:
    """A new key waiting for its one showing, held in memory.

    The key is made when the member posts the form, and shown on the page the post redirects to (a state change is a
    post and a redirect, spec rule 4). It cannot ride in the redirect or the cookie, so it waits here under a random
    token, for a few minutes, and the first read takes it out. A restart forgets it, and the member makes another.
    """

    def __init__(self) -> None:
        self._held: dict[str, tuple[int, str, float]] = {}
        self._lock = threading.Lock()

    def put(self, member_id: int, key: str) -> str:
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._expire()
            self._held[token] = (member_id, key, time.monotonic() + REVEAL_FOR)
        return token

    def take(self, token: str | None, member_id: int) -> str | None:
        """The key held under ``token`` for this member, once. Anybody else's token, or a spent one, gets nothing."""
        with self._lock:
            self._expire()
            held = self._held.get(token or "")
            if held is None or held[0] != member_id:
                return None
            del self._held[token]
            return held[1]

    def _expire(self) -> None:
        now = time.monotonic()
        for token in [token for token, (_, _, until) in self._held.items() if until <= now]:
            del self._held[token]


__all__ = [
    "Authenticated", "DEFAULT_EXPIRY", "DEFAULT_SCOPE", "EXPIRIES", "KeyInfo", "NoSuchKey", "PREFIX", "READ_METHODS",
    "REVEALS_KEY", "Reveals", "Scope", "StoredKey", "all_keys", "authenticate", "bearer_key", "clean_label",
    "create_key", "keys_of", "make_key", "require_scope", "revoke_key", "void_member_keys",
]
