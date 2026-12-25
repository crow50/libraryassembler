"""History: the reads the pages (slice 5) and the API answer from the spine (#83, ADR 0003, spec 4.3).

Service functions: each takes the session it reads in and returns plain data, so a page, the API and later MCP all
show the same thing. They answer the household's questions: what happened to a media or a copy and who did it, where
a field's value came from, why a release was rejected or blocklisted, and, for admins, everything that happened,
filtered. Lists are newest first and paged with the API's cursor helper.

History reads "by Sam, through key agent-laptop": the member is who answers for it, and the key is how a program did
it. Nothing here writes.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import Select, and_, or_, select, union
from sqlalchemy.orm import Session, selectinload

from .. import reasons
from ..api.paging import paginate
from ..api.schemas import PageParams
from ..refusal import Refusal
from ..members.models import Member
from .models import Activity, Agent, Association, Derivation, Entity, Usage
from .vocabulary import ActivityKind, AgentKind, AssociationRole, EntityKind

#: How far back a value's derivation is followed. A value is edited a handful of times; this only stops a loop.
MAX_DERIVATION_DEPTH = 50


# --- what a read returns ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Person:
    """An agent as History names it."""

    kind: str  # member, library, service or api_key
    name: str
    reference: str
    #: A member who has been removed. They stay in History as a name, and History says so (#115).
    removed: bool = False

    @property
    def label(self) -> str:
        """The name as History shows it: "Sam", or "Sam (removed)"."""
        return f"{self.name} (removed)" if self.removed else self.name


@dataclass(frozen=True, slots=True)
class HistoryItem:
    """One thing that happened, with who answers for it and how it was made."""

    activity_id: int
    kind: str
    started_at: datetime
    ended_at: datetime | None
    outcome: str
    through: str
    responsible: Person | None
    key: Person | None  # the API key's agent, when a program did it
    services: tuple[Person, ...]
    reason_code: str | None
    reason: str | None  # the reason's sentence, built from its details

    @property
    def by(self) -> str:
        """"Sam", or "Sam, through key agent-laptop", or the component for background work."""
        who = self.responsible.label if self.responsible else "unknown"
        return f"{who}, through key {self.key.name}" if self.key else who


@dataclass(frozen=True, slots=True)
class Page:
    items: list[HistoryItem]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ValueStep:
    """One value of a field and how it came to be: who or what supplied it, and when."""

    entity_id: int
    value: Any
    recorded_at: datetime
    origin: str  # person, provider, library or file
    source: Person | None
    through: str | None
    key: Person | None
    activity_id: int | None


@dataclass(frozen=True, slots=True)
class FieldOrigin:
    """Where a field's current value came from, and the values it was derived from, newest first."""

    media_id: str
    field: str
    current: ValueStep
    derived_from: list[ValueStep] = field(default_factory=list)


# --- building items -----------------------------------------------------------------------------------------------


def _person(agent: Agent | None, removed: frozenset[str] = frozenset()) -> Person | None:
    if agent is None:
        return None
    gone = agent.kind == AgentKind.MEMBER.value and agent.reference in removed
    return Person(agent.kind, agent.name, agent.reference, gone)


def removed_members(session: Session) -> frozenset[str]:
    """The ids (as the spine keeps them, text) of the members who have been removed."""
    return frozenset(str(member_id) for member_id in session.scalars(
        select(Member.id).where(Member.removed_at.is_not(None))))


def _item(activity: Activity, removed: frozenset[str] = frozenset()) -> HistoryItem:
    roles: dict[str, list[Agent]] = {}
    for association in activity.associations:
        roles.setdefault(association.role, []).append(association.agent)
    sentence = None
    if activity.reason_code:
        sentence = reasons.sentence(activity.reason_code, activity.reason_details or {})
    return HistoryItem(
        activity_id=activity.id,
        kind=activity.kind,
        started_at=activity.started_at,
        ended_at=activity.ended_at,
        outcome=activity.outcome,
        through=activity.through,
        responsible=_person(next(iter(roles.get(AssociationRole.RESPONSIBLE.value, [])), None), removed),
        key=_person(next(iter(roles.get(AssociationRole.DELEGATE.value, [])), None)),
        services=tuple(_person(agent) for agent in roles.get(AssociationRole.SERVICE.value, [])),
        reason_code=activity.reason_code,
        reason=sentence,
    )


def _page(session: Session, statement: Select, params: PageParams) -> Page:
    """Run an ``(activity id, started_at)`` selection newest first, then load the activities with who did them."""
    rows, cursor = paginate(session, statement, [Activity.started_at, Activity.id], params, descending=True)
    ids = [row.id for row in rows]
    loaded = {
        activity.id: activity
        for activity in session.scalars(
            select(Activity).where(Activity.id.in_(ids)).options(
                selectinload(Activity.associations).selectinload(Association.agent)
            )
        )
    }
    removed = removed_members(session)
    return Page([_item(loaded[activity_id], removed) for activity_id in ids], cursor)


def _touching(subjects: Sequence[tuple[EntityKind, str]]) -> Select:
    """The activities that generated or used an entity about any of these subjects."""
    match = or_(*[and_(Entity.kind == kind.value, Entity.subject_id == subject) for kind, subject in subjects])
    generated = select(Entity.generated_by_id.label("id")).where(match, Entity.generated_by_id.is_not(None))
    used = select(Usage.activity_id.label("id")).join(Entity, Entity.id == Usage.entity_id).where(match)
    touching = union(generated, used).subquery()
    return select(Activity.id, Activity.started_at).where(Activity.id.in_(select(touching.c.id)))


# --- the admin page's filters ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Filters:
    """What the admin History page narrows the log by. Empty means everything."""

    member: int | None = None
    kind: str | None = None
    since: date | None = None  # inclusive
    until: date | None = None  # inclusive: the whole of that day
    media: int | None = None

    def as_query(self, **extra: str | None) -> dict[str, str]:
        """The filters as a query string's pairs, with any ``extra`` (a cursor, say) added."""
        found = {"member": self.member, "kind": self.kind, "since": self.since, "until": self.until,
                 "media": self.media, **extra}
        return {name: str(value) for name, value in found.items() if value not in (None, "")}


def _invalid(field: str, problem: str) -> Refusal:
    return Refusal("history_filter_invalid", {"field": field, "problem": problem})


def parse_filters(args: Mapping[str, Any]) -> Filters:
    """Filters from a query string or a request's values; ``Refusal`` (``history_filter_invalid``) for one that is not
    a member id, a kind of event the library records, or a date as YYYY-MM-DD."""

    def number(name: str) -> int | None:
        text = str(args.get(name) or "").strip()
        if not text:
            return None
        if not text.isdigit():
            raise _invalid(name, "must be a number")
        return int(text)

    def day(name: str) -> date | None:
        text = str(args.get(name) or "").strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise _invalid(name, "must be a date written YYYY-MM-DD") from None

    kind = str(args.get("kind") or "").strip() or None
    if kind is not None and kind not in {item.value for item in ActivityKind}:
        raise _invalid("kind", "is not a kind of event the library records")
    since, until = day("since"), day("until")
    if since and until and until < since:
        raise _invalid("until", "is before the since date")
    return Filters(number("member"), kind, since, until, number("media"))


def log(session: Session, filters: Filters, params: PageParams | None = None) -> Page:
    """The admin History page's read: everything, or one media's history, narrowed by the filters."""
    if filters.media is not None:
        return media_history(session, filters.media, params)
    since = datetime.combine(filters.since, time.min, tzinfo=timezone.utc) if filters.since else None
    until = None
    if filters.until:
        until = datetime.combine(filters.until + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return activity_log(session, member=filters.member, kind=filters.kind, since=since, until=until, params=params)


def members_seen(session: Session) -> list[Person]:
    """Every member History has ever named, removed ones too, by name, for the filter's choices."""
    agents = session.scalars(select(Agent).where(Agent.kind == AgentKind.MEMBER.value).order_by(Agent.name, Agent.id))
    return [Person(agent.kind, agent.name, agent.reference) for agent in agents]


# --- the reads ----------------------------------------------------------------------------------------------------


def media_history(session: Session, media_id: int | str, params: PageParams | None = None) -> Page:
    """What happened to a media, newest first: its own entity and every field value recorded about it."""
    return _page(
        session,
        _touching([(EntityKind.MEDIA, str(media_id)), (EntityKind.FIELD_VALUE, f"media:{media_id}")]),
        params or PageParams(),
    )


def copy_history(session: Session, copy_id: int | str, params: PageParams | None = None) -> Page:
    """What happened to a copy, newest first: arrival, identification, each move and each undo."""
    return _page(session, _touching([(EntityKind.COPY, str(copy_id))]), params or PageParams())


def release_history(session: Session, release_id: str, params: PageParams | None = None) -> Page:
    """What was done about a release, newest first, with the sentence of the reason it was rejected or blocklisted."""
    return _page(session, _touching([(EntityKind.RELEASE, release_id)]), params or PageParams())


def member_history(session: Session, member_id: int | str, params: PageParams | None = None) -> Page:
    """What happened to a member, newest first: added, made an admin or a plain member, removed.

    It answers for a removed member too, by the name they had, because the spine keeps the agent and the entities.
    """
    return _page(session, _touching([(EntityKind.MEMBER, str(member_id))]), params or PageParams())


def activity_log(
    session: Session,
    *,
    member: int | str | None = None,
    kind: ActivityKind | str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    params: PageParams | None = None,
) -> Page:
    """Everything that happened, for admins, newest first, filtered by member, kind of event and date.

    ``member`` is the id of the member answerable for it, including what a program did with their key. ``since`` is
    inclusive and ``until`` exclusive.
    """
    statement = select(Activity.id, Activity.started_at)
    if member is not None:
        responsible = (
            select(Association.activity_id)
            .join(Agent, Agent.id == Association.agent_id)
            .where(Association.role == AssociationRole.RESPONSIBLE.value, Agent.kind == AgentKind.MEMBER.value,
                   Agent.reference == str(member))
        )
        statement = statement.where(Activity.id.in_(responsible))
    if kind is not None:
        statement = statement.where(Activity.kind == ActivityKind(kind).value)
    if since is not None:
        statement = statement.where(Activity.started_at >= since)
    if until is not None:
        statement = statement.where(Activity.started_at < until)
    return _page(session, statement, params or PageParams())


def field_origin(session: Session, media_id: int | str, field_name: str) -> FieldOrigin | None:
    """Where a field's current value came from, and what it was derived from. ``None`` if it was never recorded.

    The current value is the newest one that was not reverted. Each step says whether a person, a provider, the
    library (a chosen value) or the file itself supplied it: a value with no generating activity is embedded file
    metadata, recorded as read (ADR 0003).
    """
    subject = f"media:{media_id}"
    values = _values_of(session, subject, field_name)
    live = [entity for entity in values if entity.invalidated_by_id is None]
    if not live:
        return None
    current = live[0]
    removed = removed_members(session)
    chain: list[ValueStep] = []
    seen = {current.id}
    frontier = [current]
    while frontier and len(chain) < MAX_DERIVATION_DEPTH:
        sources = session.scalars(
            select(Entity).join(Derivation, Derivation.used_entity_id == Entity.id)
            .where(Derivation.generated_entity_id.in_([entity.id for entity in frontier]))
            .order_by(Entity.created_at.desc(), Entity.id.desc())
        ).all()
        frontier = [entity for entity in sources if entity.id not in seen]
        seen.update(entity.id for entity in frontier)
        chain.extend(_step(entity, removed) for entity in frontier)
    return FieldOrigin(str(media_id), field_name, _step(current, removed), chain)


def latest_value(session: Session, media_id: int | str, field_name: str) -> Entity | None:
    """The newest value of a field that was not reverted, as an entity to derive the next one from; ``None`` if none."""
    values = _values_of(session, f"media:{media_id}", field_name)
    live = [entity for entity in values if entity.invalidated_by_id is None]
    return live[0] if live else None


def _values_of(session: Session, subject: str, field_name: str, *, waiting: bool = False) -> list[Entity]:
    """Every value recorded for a field, newest first. A chosen value that is waiting to be applied (``applied`` is
    false: the winner of a media that has files filed under its old name, ADR 0008) is not a current value, and is
    returned only when ``waiting`` is true."""
    values = session.scalars(
        select(Entity).where(
            Entity.kind == EntityKind.FIELD_VALUE.value, Entity.subject_id == subject,
            Entity.attributes["field"].as_string() == field_name,
        ).order_by(Entity.created_at.desc(), Entity.id.desc())
    )
    return [entity for entity in values if ((entity.attributes or {}).get("applied", True) is True) is not waiting]


def waiting_value(session: Session, media_id: int | str, field_name: str) -> Entity | None:
    """The newest chosen value for a field that is waiting to be applied and is newer than the current value."""
    subject = f"media:{media_id}"
    waiting = [entity for entity in _values_of(session, subject, field_name, waiting=True)
               if entity.invalidated_by_id is None]
    current = latest_value(session, media_id, field_name)
    if not waiting:
        return None
    if current is not None and (current.created_at, current.id) > (waiting[0].created_at, waiting[0].id):
        return None
    return waiting[0]


def all_values(session: Session, media_id: int | str, field_name: str) -> list[Entity]:
    """Every applied value of a field, reverted ones too, newest first."""
    return _values_of(session, f"media:{media_id}", field_name)


def _step(entity: Entity, removed: frozenset[str] = frozenset()) -> ValueStep:
    activity = entity.generated_by
    item = _item(activity, removed) if activity is not None else None
    attributed = list(entity.attributed_to)
    if attributed:
        origin, source = "provider", _person(attributed[0])
    elif item is None:
        origin, source = "file", None
    elif item.services:
        origin, source = "provider", item.services[0]
    elif item.responsible and item.responsible.kind == AgentKind.MEMBER.value:
        origin, source = "person", item.responsible
    else:
        origin, source = "library", item.responsible
    return ValueStep(
        entity_id=entity.id,
        value=(entity.attributes or {}).get("value"),
        recorded_at=entity.created_at,
        origin=origin,
        source=source,
        through=item.through if item else None,
        key=item.key if item else None,
        activity_id=item.activity_id if item else None,
    )


__all__ = [
    "FieldOrigin",
    "HistoryItem",
    "Page",
    "Person",
    "ValueStep",
    "activity_log",
    "all_values",
    "copy_history",
    "field_origin",
    "media_history",
    "member_history",
    "release_history",
    "waiting_value",
]
