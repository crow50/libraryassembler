"""Members: who is in the household, what role they have, and changes to either (spec 3 and 4.1, #84).

Service functions the pages, the API and the command line all call. Each takes the database session it works in and
the ``Acting`` that says who is acting, in what role and how, and each change is recorded through the provenance
recording API in the same transaction (spec 4.3). Nothing here commits, and a function refuses before it writes
(``refusal.py``).

At least one admin always exists. Demoting or removing the last admin is refused with a reason. A removed member
stays in History as a name: the agent on the spine keeps it, and so does the member row.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..provenance import Agent, Entity
from ..provenance import recording
from ..provenance.recording import Actor, ApiKey, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, AgentKind, EntityKind, Through
from ..refusal import Refusal
from . import keys, passwords, throttle
from .models import NAME_LENGTH, Member, name_key
from .roles import Area, Role, require


class NoSuchMember(LookupError):
    """There is no member, or no member who is still here, with that id."""


@dataclass(frozen=True, slots=True)
class Acting:
    """Who is making a change, in what role, and how: what every service function needs to check and to record."""

    actor: Actor
    role: Role
    through: Through
    #: The signed-in member's id; ``None`` for the command line, which acts as nobody in particular.
    member_id: int | None = None

    @classmethod
    def of(cls, member: Member, *, through: Through = Through.WEB, key: ApiKey | None = None) -> Acting:
        """A signed-in member, at the page, or through an API key (the key's label is recorded, never the key)."""
        actor = (Actor.member_through_key(member.id, member.name, key.key_id, key.label) if key
                 else Actor.member(member.id, member.name))
        return cls(actor, Role(member.role), through, member.id)

    @classmethod
    def command_line(cls) -> Acting:
        """Whoever runs a command on the machine. It holds the data directory, so it holds an admin's authority."""
        return cls(Actor.library("cli"), Role.ADMIN, Through.CLI)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- reads --------------------------------------------------------------------------------------------------------


def get(session: Session, member_id: int) -> Member:
    """The member who is still here with this id, or ``NoSuchMember``."""
    member = session.get(Member, member_id)
    if member is None or member.removed_at is not None:
        raise NoSuchMember(f"there is no member {member_id}")
    return member


def normalise_name(name: str) -> str:
    """A name as typed, in one Unicode form and without the spaces around it. Not yet checked: see ``clean_name``."""
    return unicodedata.normalize("NFC", name or "").strip()


def find(session: Session, name: str) -> Member | None:
    """The member who is still here with this name, in any case, or ``None``."""
    return session.scalars(
        select(Member).where(Member.name_key == name_key(normalise_name(name)), Member.removed_at.is_(None))
    ).first()


def require_admin(acting: Acting) -> None:
    """Refuse, with ``role_admin_only``, anybody who may not change members. The Members pages ask this first."""
    require(acting.role, Area.MEMBERS)


def members_for_admin(session: Session, acting: Acting) -> list[Member]:
    """The members of the household, for the page where an admin looks after them. Admins only."""
    require_admin(acting)
    return members(session)


def members(session: Session, *, include_removed: bool = False) -> list[Member]:
    """The members by name; those who were removed only when asked for."""
    statement = select(Member).order_by(Member.name_key, Member.id)
    if not include_removed:
        statement = statement.where(Member.removed_at.is_(None))
    return list(session.scalars(statement))


def has_admin(session: Session) -> bool:
    """Whether the library has an admin. Until it has, only the setup page can make one (#85)."""
    return session.scalar(select(func.count(Member.id)).where(
        Member.role == Role.ADMIN.value, Member.removed_at.is_(None))) > 0


# --- changes ------------------------------------------------------------------------------------------------------


def clean_name(name: str) -> str:
    """A member's name as it is kept: Unicode NFC, trimmed, 1 to 100 characters that can be shown. Else a refusal."""
    cleaned = normalise_name(name)
    if not cleaned:
        raise Refusal("member_name_invalid", {"problem": "cannot be empty"})
    if len(cleaned) > NAME_LENGTH:
        raise Refusal("member_name_invalid", {"problem": f"cannot be longer than {NAME_LENGTH} characters"})
    if any(unicodedata.category(character).startswith("C") for character in cleaned):
        raise Refusal("member_name_invalid", {"problem": "cannot hold control or invisible characters"})
    return cleaned


def create_member(session: Session, acting: Acting, *, name: str, role: Role | str, password_hash: str,
                  now: datetime | None = None) -> Member:
    """Add a member. Admins only; the name must be free among the members who are still here."""
    require(acting.role, Area.MEMBERS)
    member = _add(session, acting.actor, acting.through, name=name, role=role, password_hash=password_hash, now=now)
    return member


def _add(session: Session, actor: Actor | None, through: Through, *, name: str, role: Role | str,
         password_hash: str, now: datetime | None) -> Member:
    """Insert a member and record it. ``actor`` is ``None`` when the member is the one acting (the first admin)."""
    when = now or _now()
    name = clean_name(name)
    if find(session, name) is not None:
        raise Refusal("member_name_taken", {"name": name})
    member = Member(name=name, name_key=name_key(name), role=Role(role).value, password_hash=password_hash,
                    session_counter=0, created_at=when)
    session.add(member)
    session.flush()
    _record(session, actor or Actor.member(member.id, member.name), through, ActivityKind.MEMBER_ADDED, member,
            previous=None, when=when)
    return member


def add_first_admin(session: Session, *, name: str, password_hash: str, now: datetime | None = None) -> Member:
    """Make the first admin, who acts for themselves. Refused once the library has an admin.

    Only the setup page calls this, and only with a valid setup code (``setup.py``); the check here is the
    backstop, so the library can never be left with a second way in.
    """
    if has_admin(session):
        raise Refusal("setup_closed")
    return _add(session, None, Through.WEB, name=name, role=Role.ADMIN, password_hash=password_hash, now=now)


def change_role(session: Session, acting: Acting, member_id: int, role: Role | str,
                now: datetime | None = None) -> Member:
    """Make a member an admin or a plain member. The last admin cannot be demoted."""
    require(acting.role, Area.MEMBERS)
    role = Role(role)
    member = get(session, member_id)
    if member.role == role.value:
        return member
    if member.is_admin:
        _keep_one_admin(session, member, "demoted")
    previous = latest_entity(session, member.id)
    member.role = role.value
    session.flush()
    _record(session, acting.actor, acting.through, ActivityKind.MEMBER_ROLE_CHANGED, member, previous=previous,
            when=now or _now())
    return member


def remove_member(session: Session, acting: Acting, member_id: int, now: datetime | None = None) -> Member:
    """Remove a member: they can no longer sign in, and every session of theirs is void. The last admin stays."""
    require(acting.role, Area.MEMBERS)
    member = get(session, member_id)
    if member.is_admin:
        _keep_one_admin(session, member, "removed")
    when = now or _now()
    previous = latest_entity(session, member.id)
    member.removed_at = when
    member.password_hash = None
    member.session_counter += 1
    session.flush()
    _record(session, acting.actor, acting.through, ActivityKind.MEMBER_REMOVED, member, previous=previous, when=when)
    keys.void_member_keys(session, acting.actor, acting.through, member.id, when)
    return member


def removed_members(session: Session, acting: Acting) -> list[Member]:
    """The members who were removed, for the page where an admin may bring one back. Admins only."""
    require_admin(acting)
    return list(session.scalars(select(Member).where(Member.removed_at.is_not(None))
                                .order_by(Member.name_key, Member.id)))


def restore_member(session: Session, acting: Acting, member_id: int, password_hash: str,
                   now: datetime | None = None) -> Member:
    """Bring a removed member back with a new password (#116). Admins only.

    Their history, which never left, is theirs again; the sessions and API keys that were voided when they were removed
    stay void (a key is made anew). Refused if the member has not been removed, or if somebody who is here now has taken
    their name since: they would be two people with one name.
    """
    require(acting.role, Area.MEMBERS)
    member = session.get(Member, member_id)
    if member is None:
        raise NoSuchMember(f"there is no member {member_id}")
    if member.removed_at is None:
        raise Refusal("member_not_removed", {"member": member.name})
    if find(session, member.name) is not None:
        raise Refusal("member_name_taken", {"name": member.name})
    when = now or _now()
    previous = latest_entity(session, member.id)
    member.removed_at = None
    member.password_hash = password_hash
    member.session_counter += 1
    session.flush()
    _record(session, acting.actor, acting.through, ActivityKind.MEMBER_RESTORED, member, previous=previous, when=when)
    return member


def reset_password(session: Session, acting: Acting, member_id: int, new_password: str,
                   now: datetime | None = None) -> Member:
    """An admin, or the command line, sets a member's password. The member is signed out everywhere.

    The new password has to pass the same rules as any other, and is checked before anything is written.
    """
    require(acting.role, Area.MEMBERS)
    member = get(session, member_id)
    password_hash = passwords.hash_new(new_password)
    when = now or _now()
    member.password_hash = password_hash
    member.session_counter += 1
    session.flush()
    _record_event(session, acting.actor, acting.through, ActivityKind.PASSWORD_RESET, member, when)
    keys.void_member_keys(session, acting.actor, acting.through, member.id, when)  # every API key is void (ADR 0009)
    return member


def change_password(session: Session, acting: Acting, current_password: str, new_password: str, *,
                    address: str | None = None, now: datetime | None = None) -> Member:
    """A member changes their own password, which needs their current one. Every session of theirs is void, and
    the page that called this keeps its own (``sessions.renew``).

    A wrong current password counts as a failed sign-in for the account, so a session left open on a shared
    computer cannot be used to guess it.
    """
    if acting.member_id is None:
        raise ValueError("only a signed-in member changes their own password")
    member = get(session, acting.member_id)
    subjects = [(throttle.SIGN_IN_ACCOUNT, name_key(member.name))]
    if address:
        subjects.append((throttle.SIGN_IN_ADDRESS, address))
    throttle.guard(session, subjects, now)
    if not passwords.verify(member.password_hash, current_password):
        throttle.fail(session, subjects, now)
        raise Refusal("password_current_wrong")
    password_hash = passwords.hash_new(new_password)
    throttle.clear(session, subjects[0])
    member.password_hash = password_hash
    member.session_counter += 1
    session.flush()
    _record_event(session, acting.actor, acting.through, ActivityKind.PASSWORD_CHANGED, member, now or _now())
    return member


def sign_out_everywhere(session: Session, acting: Acting, now: datetime | None = None) -> Member:
    """A member ends every session of their own, in every browser, by raising their session counter."""
    if acting.member_id is None:
        raise ValueError("only a signed-in member signs themselves out")
    member = get(session, acting.member_id)
    member.session_counter += 1
    session.flush()
    _record_event(session, acting.actor, acting.through, ActivityKind.SIGNED_OUT_EVERYWHERE, member, now or _now())
    return member


def _keep_one_admin(session: Session, member: Member, action: str) -> None:
    """Refuse when ``member`` is the only admin. The admins are locked first, so two admins changed at once on
    PostgreSQL cannot both pass and leave none (SQLite has one writer, so it needs no lock)."""
    admins = session.scalars(select(Member).where(Member.role == Role.ADMIN.value, Member.removed_at.is_(None))
                             .order_by(Member.id).with_for_update()).all()
    if len(admins) <= 1:
        raise Refusal("member_last_admin", {"member": member.name, "action": action})


# --- the spine ----------------------------------------------------------------------------------------------------


def latest_entity(session: Session, member_id: int) -> Entity | None:
    """The newest recorded version of a member, which the next change is derived from."""
    return session.scalars(
        select(Entity).where(Entity.kind == EntityKind.MEMBER.value, Entity.subject_id == str(member_id))
        .order_by(Entity.id.desc())
    ).first()


def _record(session: Session, actor: Actor, through: Through, kind: ActivityKind, member: Member, *,
            previous: Entity | None, when: datetime) -> Entity:
    """Record a change to a member. The member as they are now is a new version, derived from the one before."""
    attributes = {"name": member.name, "role": member.role, "removed": member.removed_at is not None}
    _, [entity] = recording.record(
        session, kind, actor, through=through, outcome=ActivityOutcome.SUCCEEDED,
        used=[previous] if previous else [],
        generated=[NewEntity(EntityKind.MEMBER, subject_id=str(member.id), attributes=attributes,
                             derived_from=[previous] if previous else [])],
        now=when,
    )
    return entity


def _record_event(session: Session, actor: Actor, through: Through, kind: ActivityKind, member: Member,
                  when: datetime) -> None:
    """Record something done to a member that leaves no new version of them: a password set. It used their entity;
    what the password is, or was, is never recorded."""
    previous = latest_entity(session, member.id)
    recording.record(session, kind, actor, through=through, outcome=ActivityOutcome.SUCCEEDED,
                     used=[previous] if previous else [], now=when)


def agent_of(session: Session, member_id: int) -> Agent | None:
    """The member's agent on the spine, which keeps their name in History whatever happens to the member."""
    return session.scalars(
        select(Agent).where(Agent.kind == AgentKind.MEMBER.value, Agent.reference == str(member_id))
    ).first()


__all__ = [
    "Acting",
    "NoSuchMember",
    "add_first_admin",
    "agent_of",
    "change_password",
    "change_role",
    "clean_name",
    "create_member",
    "find",
    "get",
    "has_admin",
    "latest_entity",
    "members",
    "members_for_admin",
    "normalise_name",
    "remove_member",
    "require_admin",
    "reset_password",
    "sign_out_everywhere",
]
