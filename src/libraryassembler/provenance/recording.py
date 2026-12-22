"""The one way to write to the provenance spine (ADR 0003, ADR 0009, spec 4.3).

Every component records through this module and nothing else: a move, a settings change, a metadata edit, a grab.
It resolves who acted, writes the activity with its outcome and how it was made, links the entities it used and
generated, and checks the reason against the closed list. There is no second write path to drift from it.

**It never commits.** Every function adds to the session it is given and flushes, so the record is made in the same
transaction as the change it describes: if that change is rolled back, so is its record, and if the record cannot be
written, the change does not happen.

**Secrets are never recorded.** A secret setting's change is "changed by X at T" with no value (ADR 0006), and any
attribute or detail that looks like a secret or an API key is refused outright, so a careless caller fails in
testing and not in History.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from .models import Activity, Agent, Association, Attribution, Derivation, Entity, JournalEntry, Usage
from .vocabulary import (
    ActivityKind,
    ActivityOutcome,
    AgentKind,
    AssociationRole,
    EntityKind,
    JournalMethod,
    JournalState,
    Through,
)

#: A whole LibraryAssembler API key (docs/api.md), wherever it turns up in a value.
_API_KEY = re.compile(r"\bla_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")
#: Names that say a value is a secret. A key with one of these in it is refused, whatever its value.
_SECRET_NAME = re.compile(r"password|passwd|secret|token|api[_-]?key|credential|authorization|private[_-]?key", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- who acted ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Who:
    """An agent, as the caller knows it: its kind, its stable id within the kind, and the name History shows."""

    kind: AgentKind
    reference: str
    name: str


@dataclass(frozen=True, slots=True)
class ApiKey:
    """An API key as the spine knows it: its id and label, never the key (docs/api.md)."""

    key_id: str
    label: str


@dataclass(frozen=True, slots=True)
class Actor:
    """Who is answerable for an activity, and the API key it went through, if any.

    A member is responsible for what they do on a page and for what a program does with their key. The library is
    responsible for background work, named by component.
    """

    responsible: Who
    key: ApiKey | None = None

    @classmethod
    def member(cls, member_id: int | str, name: str) -> Actor:
        return cls(Who(AgentKind.MEMBER, str(member_id), name))

    @classmethod
    def member_through_key(cls, member_id: int | str, name: str, key_id: str, label: str) -> Actor:
        return cls(Who(AgentKind.MEMBER, str(member_id), name), ApiKey(key_id, label))

    @classmethod
    def library(cls, component: str) -> Actor:
        """The library itself, named by component: scheduler, ingestion worker, importer, follows."""
        return cls(Who(AgentKind.LIBRARY, component, component))


def service(name: str, reference: str | None = None) -> Who:
    """An external service that took part: a metadata provider, an indexer or a download client, named."""
    return Who(AgentKind.SERVICE, reference or name.lower(), name)


def ensure_agent(session: Session, who: Who, *, now: datetime | None = None) -> Agent:
    """The agent for ``who``, created the first time it is seen.

    An agent is never changed or deleted afterwards, so a removed member stays in History under the name they had.
    """
    agent = session.scalars(
        select(Agent).where(Agent.kind == who.kind.value, Agent.reference == who.reference)
    ).first()
    if agent is None:
        agent = Agent(kind=who.kind, reference=who.reference, name=who.name, created_at=now or _now())
        session.add(agent)
        session.flush()
    return agent


def ensure_key_agent(session: Session, key: ApiKey, member: Agent, *, now: datetime | None = None) -> Agent:
    """The software agent for an API key, acting on behalf of ``member``. The key's id is stored, never the key."""
    agent = session.scalars(
        select(Agent).where(Agent.kind == AgentKind.API_KEY.value, Agent.reference == key.key_id)
    ).first()
    if agent is None:
        agent = Agent(kind=AgentKind.API_KEY, reference=key.key_id, name=key.label, acted_on_behalf_of=member,
                      created_at=now or _now())
        session.add(agent)
        session.flush()
    elif agent.acted_on_behalf_of_id != member.id:
        raise ValueError(f"API key {key.key_id} belongs to another member; a key acts for one member only")
    return agent


# --- what it used, generated and why ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cause:
    """A reason from the closed list: the code, the kind of outcome it is for, and the details it declares."""

    code: str
    outcome: reasons.Outcome
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NewEntity:
    """An entity an activity generates, with what it was derived from and who it is attributed to."""

    kind: EntityKind
    subject_id: str | None = None
    attributes: Mapping[str, Any] | None = None
    derived_from: Sequence[Entity] = ()
    attributed_to: Sequence[Who] = ()


@dataclass(frozen=True, slots=True)
class Journal:
    """The detail of a move, written before the move is made (spec 4.9)."""

    source_path: str
    destination_path: str
    method: JournalMethod
    expected_size: int
    content_hash: str
    temp_path: str | None = None


def refuse_secrets(value: Any, where: str = "value") -> None:
    """Raise ``ValueError`` if ``value`` holds or names a secret. Applied to everything recorded in free form."""
    if isinstance(value, Mapping):
        for name, item in value.items():
            if _SECRET_NAME.search(str(name)):
                raise ValueError(f"{where} has a field named {name!r}, which looks like a secret; "
                                 "record that it changed, never its value")
            refuse_secrets(item, f"{where}.{name}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            refuse_secrets(item, f"{where}[{index}]")
    elif isinstance(value, str) and _API_KEY.search(value):
        raise ValueError(f"{where} contains an API key; only a key's id is ever recorded")


# --- recording ----------------------------------------------------------------------------------------------------


def start(
    session: Session,
    kind: ActivityKind,
    actor: Actor,
    *,
    through: Through,
    used: Iterable[Entity] = (),
    services: Iterable[Who] = (),
    journal: Journal | None = None,
    now: datetime | None = None,
) -> Activity:
    """Begin an activity: it is pending until ``finish``. A move starts with its journal, before it is made."""
    started = now or _now()
    responsible = ensure_agent(session, actor.responsible, now=started)
    activity = Activity(kind=kind, started_at=started, outcome=ActivityOutcome.PENDING, through=through)
    activity.associations.append(Association(agent=responsible, role=AssociationRole.RESPONSIBLE))
    if actor.key is not None:
        if actor.responsible.kind != AgentKind.MEMBER:
            raise ValueError("an API key acts on behalf of a member")
        delegate = ensure_key_agent(session, actor.key, responsible, now=started)
        activity.associations.append(Association(agent=delegate, role=AssociationRole.DELEGATE))
    for who in services:
        activity.associations.append(Association(agent=ensure_agent(session, who, now=started),
                                                 role=AssociationRole.SERVICE))
    session.add(activity)
    session.flush()
    for entity in used:
        session.add(Usage(activity_id=activity.id, entity_id=entity.id))
    if journal is not None:
        refuse_secrets({"journal": [journal.source_path, journal.destination_path, journal.temp_path or ""]})
        activity.journal = JournalEntry(
            source_path=journal.source_path, destination_path=journal.destination_path, temp_path=journal.temp_path,
            method=journal.method, expected_size=journal.expected_size, content_hash=journal.content_hash,
            state=JournalState.INTENDED,
        )
    session.flush()
    return activity


def finish(
    session: Session,
    activity: Activity,
    outcome: ActivityOutcome,
    *,
    cause: Cause | None = None,
    generated: Iterable[NewEntity] = (),
    now: datetime | None = None,
) -> list[Entity]:
    """End an activity with its outcome and an optional reason, and write what it generated.

    A move's journal entry is marked done or failed with it. Returns the entities generated.
    """
    if activity.outcome != ActivityOutcome.PENDING:
        raise ValueError(f"activity {activity.id} already ended as {activity.outcome}")
    if outcome == ActivityOutcome.PENDING:
        raise ValueError("an activity ends as succeeded, failed, rejected or refused, not pending")
    ended = now or _now()
    if cause is not None:
        activity.reason_details = reasons.record(cause.code, cause.outcome, cause.details)
        refuse_secrets(activity.reason_details, "reason details")
        activity.reason_code = cause.code
    activity.outcome = outcome
    activity.ended_at = ended
    if activity.journal is not None:
        activity.journal.state = JournalState.DONE if outcome == ActivityOutcome.SUCCEEDED else JournalState.FAILED
    entities = [_generate(session, activity, new, ended) for new in generated]
    session.flush()
    return entities


def record(
    session: Session,
    kind: ActivityKind,
    actor: Actor,
    *,
    through: Through,
    outcome: ActivityOutcome,
    cause: Cause | None = None,
    used: Iterable[Entity] = (),
    generated: Iterable[NewEntity] = (),
    services: Iterable[Who] = (),
    now: datetime | None = None,
) -> tuple[Activity, list[Entity]]:
    """Record an activity that is over as soon as it happens: ``start`` and ``finish`` in one."""
    activity = start(session, kind, actor, through=through, used=used, services=services, now=now)
    return activity, finish(session, activity, outcome, cause=cause, generated=generated, now=now)


def _generate(session: Session, activity: Activity, new: NewEntity, when: datetime) -> Entity:
    refuse_secrets(new.attributes or {}, "attributes")
    entity = Entity(kind=new.kind, subject_id=new.subject_id, created_at=when, generated_by=activity,
                    attributes=dict(new.attributes) if new.attributes else None)
    session.add(entity)
    session.flush()
    for source in new.derived_from:
        session.add(Derivation(generated_entity_id=entity.id, used_entity_id=source.id, activity_id=activity.id))
    for who in new.attributed_to:
        session.add(Attribution(entity_id=entity.id, agent_id=ensure_agent(session, who, now=when).id))
    return entity


# --- the activities every component records -----------------------------------------------------------------------


def record_settings_change(
    session: Session,
    actor: Actor,
    *,
    through: Through,
    setting: str,
    old: Any = None,
    new: Any = None,
    secret: bool = False,
    now: datetime | None = None,
) -> tuple[Activity, Entity]:
    """A household setting changed: who, when, old value to new (ADR 0006).

    For a secret setting only "changed" is recorded: no old value, no new value, and the values given are not
    looked at again.
    """
    if secret:
        attributes: dict[str, Any] = {"setting": setting, "redacted": True}
    else:
        attributes = {"setting": setting, "old": old, "new": new}
    activity, [entity] = record(
        session, ActivityKind.SETTINGS_CHANGE, actor, through=through, outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.SETTING, subject_id=setting, attributes=attributes)], now=now,
    )
    return activity, entity


def record_metadata_edit(
    session: Session,
    actor: Actor,
    *,
    through: Through,
    media_id: int | str,
    field_name: str,
    value: Any,
    previous: Entity | None = None,
    now: datetime | None = None,
) -> tuple[Activity, Entity]:
    """A member's edit of one field of one media. The new value is derived from the one it replaces, which is kept.

    A member's edit always wins and a refresh never overwrites it (spec rule 7); that rule is for the metadata
    component, and this only records what happened.
    """
    activity, [entity] = record(
        session, ActivityKind.METADATA_EDIT, actor, through=through, outcome=ActivityOutcome.SUCCEEDED,
        used=[previous] if previous else [],
        generated=[NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media_id}",
                             attributes={"field": field_name, "value": value},
                             derived_from=[previous] if previous else [])],
        now=now,
    )
    return activity, entity


def start_move(
    session: Session,
    actor: Actor,
    *,
    through: Through,
    journal: Journal,
    used: Iterable[Entity] = (),
    now: datetime | None = None,
) -> Activity:
    """Write the intent of a move before the file is touched. ``finish`` it once the move is made or has failed."""
    return start(session, ActivityKind.MOVE, actor, through=through, used=used, journal=journal, now=now)


__all__ = [
    "Actor",
    "ApiKey",
    "Cause",
    "Journal",
    "NewEntity",
    "Who",
    "ensure_agent",
    "ensure_key_agent",
    "finish",
    "record",
    "record_metadata_edit",
    "record_settings_change",
    "refuse_secrets",
    "service",
    "start",
    "start_move",
]
