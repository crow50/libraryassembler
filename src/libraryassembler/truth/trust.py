"""Trust scores: how far each source is believed for each field, kept on the provenance spine (ADR 0003's amendment).

A trust score is an entity (``trust_score``), one per source and field per run, attributed to its source and derived
from the score the run before gave the same source and field, so History can show a source's trust change. The
newest one that was not invalidated is the current score; a source and field with none has its seed (spec section 8).

Recording a run is one activity of kind ``truth_discovery_run`` that *used* the scores it started from and *generated*
the new ones. Computing the scores is the nightly job's (#180); this module only reads and records them.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..provenance import recording
from ..provenance.models import Activity, Entity
from ..provenance.recording import Actor, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, Through
from . import sources


@dataclass(frozen=True, slots=True)
class Trust:
    """A source's trust for one field, and what it rests on."""

    source: str
    field: str
    value: float
    seed: float
    #: How many distinct facts it claimed in the run that computed this; 0 while it is still the seed.
    claims: int
    #: The run that computed it; ``None`` while it is still the seed.
    computed_at: datetime | None
    entity_id: int | None = None

    @property
    def learned(self) -> bool:
        return self.entity_id is not None


@dataclass(frozen=True, slots=True)
class Score:
    """What a run found for one source and field, to be recorded."""

    value: float
    claims: int
    #: What the iteration learned before it was blended with the seed (see #180).
    learned: float | None = None


def subject(source: str, field: str) -> str:
    """The spine's name for a source's trust in a field: ``Open Library|title``."""
    return f"{source}|{field}"


def _row(entity: Entity) -> Trust:
    attributes = entity.attributes or {}
    source, field = attributes["source"], attributes["field"]
    return Trust(source, field, float(attributes["trust"]), float(attributes.get("seed", sources.seed(source))),
                 int(attributes.get("claims", 0)), entity.created_at, entity.id)


def current(session: Session) -> dict[tuple[str, str], Trust]:
    """The current trust of every source and field a run has scored. A pair not in the answer is still its seed."""
    return {key: _row(entity) for key, entity in entities(session).items()}


def get(scores: Mapping[tuple[str, str], Trust], source: str, field: str) -> Trust:
    """One source's trust for one field out of ``current``'s answer: its score, or its seed if none was computed."""
    found = scores.get((source, field))
    if found is not None:
        return found
    seed = sources.seed(source)
    return Trust(source, field, seed, seed, 0, None)


def values(session: Session, field: str, claimants: list[str] | None = None) -> dict[str, float]:
    """``{source: trust}`` for a field, for the sources named (or every known source)."""
    scores = current(session)
    return {source: get(scores, source, field).value for source in claimants or list(sources.SEEDS)}


def listing(session: Session) -> list[Trust]:
    """Every known source and field with its current trust: a computed one, or the seed. Sources by name."""
    scores = current(session)
    known = sorted({*sources.SEEDS, *(source for source, _ in scores)})
    return [get(scores, source, field) for source in known for field in sources.FIELDS]


@dataclass(frozen=True, slots=True)
class RecordedRun:
    activity: Activity
    #: The scores this run generated, by ``(source, field)``.
    scores: dict[tuple[str, str], Entity]


def record_run(
    session: Session,
    actor: Actor,
    *,
    through: Through,
    scores: Mapping[tuple[str, str], Score],
    now: datetime | None = None,
) -> RecordedRun:
    """Record one truth discovery run: it used the scores it started from and generated these, each derived from the
    last. A source and field the run did not score keeps the score it had. Never commits."""
    before = {key: entity for key, entity in entities(session).items() if key in scores}
    activity = recording.start(session, ActivityKind.TRUTH_DISCOVERY_RUN, actor, through=through,
                               used=before.values(), now=now)
    new = [NewEntity(EntityKind.TRUST_SCORE, subject_id=subject(source, field),
                     attributes={"source": source, "field": field, "trust": round(score.value, 6),
                                 "seed": sources.seed(source), "claims": score.claims,
                                 **({"learned": round(score.learned, 6)} if score.learned is not None else {})},
                     derived_from=[before[(source, field)]] if (source, field) in before else [],
                     attributed_to=[sources.who(source)])
           for (source, field), score in scores.items()]
    made = recording.finish(session, activity, ActivityOutcome.SUCCEEDED, generated=new, now=now)
    return RecordedRun(activity, dict(zip(scores, made)))


def entities(session: Session) -> dict[tuple[str, str], Entity]:
    """The current trust score of every source and field a run has scored, as the entities a choice can use."""
    newest = (select(func.max(Entity.id)).where(Entity.kind == EntityKind.TRUST_SCORE.value,
                                                Entity.invalidated_by_id.is_(None)).group_by(Entity.subject_id))
    found = {}
    for entity in session.scalars(select(Entity).where(Entity.id.in_(newest))):
        found[(entity.attributes["source"], entity.attributes["field"])] = entity
    return found


__all__ = ["RecordedRun", "Score", "Trust", "current", "entities", "get", "listing", "record_run", "subject", "values"]
