"""The nightly job: learn how far each source can be trusted, then choose again (ADR 0008, #180).

It reads every claim the library holds, runs TruthFinder for each field (starting from the scores the last run left, or
the seeds), records the new trust scores as one ``truth_discovery_run`` activity, and then runs the chooser again for
every media with a claim, so a winner that changed because trust moved is applied (or waits, for a media with filed
copies) and shows in History.

**Few books learn little.** What TruthFinder learns is mostly how sources differ from each other, so the learned scores
are first put back at the level of the seeds (only the differences are kept), and then blended with each source's seed
by a pseudo-count of ``PRIOR_WEIGHT`` claims: a source that has made a handful of claims keeps its seed, one that has
made hundreds is its learned score. ``PRIOR_WEIGHT`` is a PROPOSED value (spec section 8) to tune on a real library.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..provenance.models import Activity
from ..provenance.recording import Actor
from ..provenance.vocabulary import ActivityKind, Through
from . import chooser, claims, facts, sources, trust, truthfinder

log = logging.getLogger(__name__)

#: Spec section 8, PROPOSED: how many claims a source's seed counts for against what was learned.
PRIOR_WEIGHT = 10
#: The local hour after which the day's run is due.
RUN_HOUR = 3
#: What a learned score may not leave: trust stays inside (0, 1).
FLOOR, CEILING = 0.05, 0.99
#: Who is credited with the run when no member asked for it.
SCHEDULER = Actor.library("scheduler")


@dataclass(frozen=True, slots=True)
class Summary:
    """What a run covered."""

    #: Sources and fields that were scored.
    scores: int
    #: Media with at least one claim, and how many of them got a different value.
    media: int
    changed: int
    waiting: int
    disputed: int


def due(session: Session, now: datetime) -> bool:
    """True when no run has started since the most recent ``RUN_HOUR`` o'clock, server time."""
    local = now.astimezone()
    boundary = datetime.combine(local.date(), time(RUN_HOUR), tzinfo=local.tzinfo)
    if local < boundary:
        boundary -= timedelta(days=1)
    last = session.scalar(select(func.max(Activity.started_at)).where(
        Activity.kind == ActivityKind.TRUTH_DISCOVERY_RUN.value))
    return last is None or last.astimezone(timezone.utc) < boundary.astimezone(timezone.utc)


def learn(session: Session, by_media: Mapping[int, list[claims.FieldClaim]]) -> dict[tuple[str, str], trust.Score]:
    """Each source's new trust for each field it made claims about: TruthFinder over the library, then the seed."""
    scores = trust.current(session)
    learned: dict[tuple[str, str], trust.Score] = {}
    for field in facts.FIELDS:
        found = [truthfinder.Claim(claim.source, media_id, facts.fact_key(field, claim.value))
                 for media_id, group in by_media.items() for claim in group if claim.field == field]
        found = [claim for claim in found if claim.fact is not None]
        if not found:
            continue
        start = {claim.source: trust.get(scores, claim.source, field).value for claim in found}
        result = truthfinder.discover(found, facts.implication(field), start)
        learned.update({(source, field): score for source, score in _blend(field, result).items()})
    return learned


def _blend(field: str, result: truthfinder.Result) -> dict[str, trust.Score]:
    total = sum(result.claims.values())
    # Only the differences between sources are learned: put the level back at the seeds'.
    shift = sum(count * (sources.seed(source) - result.trust[source])
                for source, count in result.claims.items()) / total
    blended: dict[str, trust.Score] = {}
    for source, count in result.claims.items():
        anchored = min(max(result.trust[source] + shift, FLOOR), CEILING)
        value = (count * anchored + PRIOR_WEIGHT * sources.seed(source)) / (count + PRIOR_WEIGHT)
        blended[source] = trust.Score(value, count, learned=anchored)
    return blended


def run(session: Session, actor: Actor = SCHEDULER, *, through: Through = Through.BACKGROUND,
        now: datetime | None = None) -> Summary:
    """One truth discovery run: recompute trust across the library, record it, and choose every media again."""
    by_media = claims.collect(session)
    described = claims.descriptions(session)
    scores = learn(session, by_media)
    trust.record_run(session, actor, through=through, scores=scores, now=now)
    current, entities = trust.current(session), trust.entities(session)
    changed = waiting = disputed = 0
    touched = sorted(set(by_media) | set(described))
    for media_id in touched:
        for choice in chooser.choose_media(session, media_id, claims=by_media.get(media_id, []),
                                           described=described.get(media_id, []), scores=current,
                                           trust_entities=entities, now=now):
            changed += choice.status == chooser.APPLIED
            waiting += choice.status == chooser.WAITING
            disputed += choice.disputed
    log.info("Truth discovery scored %d source fields and looked at %d media: %d changed, %d waiting, %d disputed",
             len(scores), len(touched), changed, waiting, disputed)
    return Summary(len(scores), len(touched), changed, waiting, disputed)


__all__ = ["PRIOR_WEIGHT", "RUN_HOUR", "SCHEDULER", "Summary", "due", "learn", "run"]
