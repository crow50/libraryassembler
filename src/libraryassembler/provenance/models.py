"""The provenance spine: a subset of W3C PROV-DM in eight tables (ADR 0003, ADR 0009, spec 4.3).

Every consequential event is an **activity** with an outcome, a time and a way it was made. **Agents** are who or
what is responsible for it, and **entities** are the things it used and generated. The relations are columns where
each thing has at most one (generation, invalidation, delegation) and tables where it may have many (association,
usage, derivation, attribution). A detail table hangs off an activity: the journal is a move's.

The tables are the source of truth for provenance; a PROV document would be a projection of them (AGENTS.md). Rows
are never deleted, so every foreign key restricts: a removed member stays in history as a name.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from .. import reasons
from ..database import Base, UTCDateTime
from .vocabulary import (
    ActivityKind,
    ActivityOutcome,
    AgentKind,
    AssociationRole,
    EntityKind,
    JournalMethod,
    JournalState,
    Through,
    check,
)

#: An API key's id: eight letters and digits, shown in clear (docs/api.md). The key itself is never stored, and a
#: value shaped like a whole key (``la_…``) is refused as an agent's reference.
KEY_ID = re.compile(r"[A-Za-z0-9]{8}")


class Agent(Base):
    """Who or what acts: a member, the library by component, an external service, or an API key's software agent.

    ``reference`` is the stable id of the thing within its kind: a member's id, a component's name, a service's
    name, or an API key's id (never the key). ``name`` is what History shows, kept as it was when recorded.
    """

    __tablename__ = "agent"
    __table_args__ = (
        UniqueConstraint("kind", "reference"),
        CheckConstraint(
            "(kind = 'api_key' AND acted_on_behalf_of_id IS NOT NULL) "
            "OR (kind <> 'api_key' AND acted_on_behalf_of_id IS NULL)",
            name="delegation_is_for_api_keys",
        ),
        CheckConstraint("acted_on_behalf_of_id <> id", name="not_its_own_delegate"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    reference: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200))
    #: PROV actedOnBehalfOf: a key's software agent acts on behalf of the member whose key it is.
    acted_on_behalf_of_id: Mapped[int | None] = mapped_column(ForeignKey("agent.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    acted_on_behalf_of: Mapped[Agent | None] = relationship(remote_side=[id])

    @validates("kind")
    def _kind(self, key: str, value: str) -> str:
        return check(AgentKind, value)

    @validates("acted_on_behalf_of")
    def _on_behalf_of(self, key: str, value: Agent | None) -> Agent | None:
        if value is not None and value.kind != AgentKind.MEMBER:
            raise ValueError("an API key's agent acts on behalf of a member, not of a " + str(value.kind))
        return value


@event.listens_for(Agent, "before_insert")
@event.listens_for(Agent, "before_update")
def _a_key_is_recorded_by_its_id(mapper: Any, connection: Any, agent: Agent) -> None:
    # Checked when written, not when assigned, so it does not depend on the order the fields were set in.
    if agent.kind == AgentKind.API_KEY and not KEY_ID.fullmatch(agent.reference or ""):
        raise ValueError("an API key is recorded by its 8-character id, never by the key")


class Activity(Base):
    """Something that happened: what, when, how it ended, how it was made, and why if it did not go through."""

    __tablename__ = "activity"
    __table_args__ = (
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="ends_after_it_starts"),
        CheckConstraint("reason_code IS NOT NULL OR reason_details IS NULL", name="details_need_a_reason"),
        CheckConstraint("invalidated_by_id <> id", name="not_its_own_undo"),
        Index("ix_activity_kind_started_at", "kind", "started_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    outcome: Mapped[str] = mapped_column(String(20), default=ActivityOutcome.PENDING.value)
    #: web, api, mcp, cli, or background (ADR 0009).
    through: Mapped[str] = mapped_column(String(12))
    #: A code from the closed list in ``reasons.py`` and the details it declares.
    reason_code: Mapped[str | None] = mapped_column(String(80))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: An undo is a new activity that invalidates the earlier one, never a rewrite (ADR 0003).
    invalidated_by_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"), index=True)

    invalidated_by: Mapped[Activity | None] = relationship(remote_side=[id])
    associations: Mapped[list[Association]] = relationship(back_populates="activity", cascade="all, delete-orphan")
    used: Mapped[list[Entity]] = relationship(secondary="usage", back_populates="used_by")
    generated: Mapped[list[Entity]] = relationship(
        back_populates="generated_by", foreign_keys="Entity.generated_by_id"
    )
    journal: Mapped[JournalEntry | None] = relationship(back_populates="activity", uselist=False)

    @validates("kind")
    def _kind(self, key: str, value: str) -> str:
        return check(ActivityKind, value)

    @validates("outcome")
    def _outcome(self, key: str, value: str) -> str:
        return check(ActivityOutcome, value)

    @validates("through")
    def _through(self, key: str, value: str) -> str:
        return check(Through, value)

    @validates("reason_code")
    def _reason_code(self, key: str, value: str | None) -> str | None:
        if value is not None:
            reasons.get(value)  # raises UnknownReason for a code that is not on the list
        return value


class Entity(Base):
    """A thing the library knows about and records the history of: a media, a copy, a part, a field's value.

    ``subject_id`` points at the thing's own row (a media's id, a part's content hash) as text, so it holds any id.
    ``attributes`` holds what was recorded about it as it was then: a field's name and value, a release's name and
    size. Values are kept as new entities derived from the old, never overwritten. No secret goes in either column.
    """

    __tablename__ = "entity"
    __table_args__ = (Index("ix_entity_kind_subject_id", "kind", "subject_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[str | None] = mapped_column(String(200))
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    #: PROV wasGeneratedBy. Empty is valid: embedded file metadata is recorded as read, with no generation.
    generated_by_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"), index=True)
    #: PROV wasInvalidatedBy: the undo that reverted it.
    invalidated_by_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"), index=True)

    generated_by: Mapped[Activity | None] = relationship(back_populates="generated", foreign_keys=[generated_by_id])
    invalidated_by: Mapped[Activity | None] = relationship(foreign_keys=[invalidated_by_id])
    used_by: Mapped[list[Activity]] = relationship(secondary="usage", back_populates="used")
    derived_from: Mapped[list[Entity]] = relationship(
        secondary="derivation",
        primaryjoin="Entity.id == derivation.c.generated_entity_id",
        secondaryjoin="Entity.id == derivation.c.used_entity_id",
        viewonly=True,
    )
    attributed_to: Mapped[list[Agent]] = relationship(secondary="attribution")

    @validates("kind")
    def _kind(self, key: str, value: str) -> str:
        return check(EntityKind, value)


class Association(Base):
    """PROV wasAssociatedWith: an agent took part in an activity, in a role."""

    __tablename__ = "association"

    activity_id: Mapped[int] = mapped_column(ForeignKey("activity.id"), primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(20), primary_key=True)

    activity: Mapped[Activity] = relationship(back_populates="associations")
    agent: Mapped[Agent] = relationship()

    @validates("role")
    def _role(self, key: str, value: str) -> str:
        return check(AssociationRole, value)


class Usage(Base):
    """PROV used: an activity read this entity."""

    __tablename__ = "usage"

    activity_id: Mapped[int] = mapped_column(ForeignKey("activity.id"), primary_key=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True, index=True)


class Derivation(Base):
    """PROV wasDerivedFrom: one entity came from another, by an activity if one is known."""

    __tablename__ = "derivation"
    __table_args__ = (CheckConstraint("generated_entity_id <> used_entity_id", name="not_derived_from_itself"),)

    generated_entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    used_entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True, index=True)
    activity_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"), index=True)


class Attribution(Base):
    """PROV wasAttributedTo: an entity is attributed to an agent, such as a provider's claim to the provider."""

    __tablename__ = "attribution"

    entity_id: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent.id"), primary_key=True, index=True)


class JournalEntry(Base):
    """The detail of a move activity, written before the move so a restart can finish or undo it (spec 4.9).

    ``content_hash`` is the SHA-256 of the file as lowercase hex. ``temp_path`` is the temporary name a copy across
    filesystems is made under in the destination folder, so recovery can tell a half-made copy from a finished one.
    """

    __tablename__ = "journal_entry"
    __table_args__ = (Index("ix_journal_entry_state", "state"),)

    activity_id: Mapped[int] = mapped_column(ForeignKey("activity.id"), primary_key=True)
    source_path: Mapped[str] = mapped_column(Text)
    destination_path: Mapped[str] = mapped_column(Text)
    temp_path: Mapped[str | None] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(12))
    expected_size: Mapped[int] = mapped_column(BigInteger)
    content_hash: Mapped[str] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(String(12), default=JournalState.INTENDED.value)

    activity: Mapped[Activity] = relationship(back_populates="journal")

    @validates("method")
    def _method(self, key: str, value: str) -> str:
        return check(JournalMethod, value)

    @validates("state")
    def _state(self, key: str, value: str) -> str:
        return check(JournalState, value)


__all__ = [
    "Activity",
    "Agent",
    "Association",
    "Attribution",
    "Derivation",
    "Entity",
    "JournalEntry",
    "Usage",
]
