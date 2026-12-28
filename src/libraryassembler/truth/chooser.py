"""The chooser: from the claims about a media to the value of each of its fields (ADR 0008, #179).

For one media it reads the claims from the kept records (``claims``), weighs them with the current trust scores in one
pass (``truthfinder.confidences``: a single lookup uses the scores as they are; learning them is the nightly job's) and
records the winner of each single-valued field as a chosen value: a ``field_value`` entity that names the records that
supported it, the runner-up and its sources, and whether the contest was close (``disputed``). Claims and the choice are
kept apart, so a choice can be made again when trust moves.

* **A member's edit is not a vote.** A field a member set is left exactly as it is and nothing is recorded; a refresh
  never overwrites it. A value a member took back with Undo is not chosen again.
* **A title or author that would rename filed copies waits** (ADR 0008: it waits in the bulk preview, which is not built
  yet). The winner is recorded as not applied and the media keeps its value.
* **A description** is not a fact to vote on: it comes from the most trusted source that has one.
* A choice that changes nothing is not recorded again.

Services never commit.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ..library import fields
from ..library import media as media_service
from ..library import series as series_service
from ..library.models import Media
from ..members import Acting, Role
from ..provenance import history, recording
from ..provenance.models import Entity
from ..provenance.recording import Actor, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, Through
from ..refusal import Refusal
from . import claims as claims_module
from . import facts, sources, trust, truthfinder
from .claims import FieldClaim

#: Spec section 8: the contest is close when the winner's confidence is within this of the runner-up's. PROPOSED.
MARGIN = 0.1
#: Who a chosen value is credited to: the library, by component (ADR 0008).
LIBRARY = Actor.library("truth discovery")
#: Who links a media to the series the claims chose.
_SERIES_ACTING = Acting(LIBRARY, Role.MEMBER, Through.BACKGROUND, None)
#: The fields that are columns of a media; the rest are held by their chosen value alone.
COLUMNS = ("title", "authors", "description")
#: A change to these would rename or move files that are already filed.
FILE_NAMING = ("title", "authors")

APPLIED, UNCHANGED, KEPT, WAITING = "applied", "unchanged", "kept", "waiting"


@dataclass(frozen=True, slots=True)
class Choice:
    """What happened to one field."""

    field: str
    #: ``applied`` (a new value was chosen and set), ``unchanged``, ``kept`` (a member set it, so the claims were not
    #: used) or ``waiting`` (it would rename filed copies).
    status: str
    value: Any = None
    disputed: bool = False
    sources: tuple[str, ...] = ()


def _stable(fact: Hashable) -> str:
    """A fact as text that is the same on every run (a frozenset's own order is not)."""
    return json.dumps(sorted(fact) if isinstance(fact, (set, frozenset)) else fact, default=str)


def _shown(field: str, value: Any) -> Any:
    """A claim's value as the chosen value keeps it: plain JSON."""
    if field in ("authors", "narrators"):
        return [str(name) for name in ([value] if isinstance(value, str) else value)]
    if field in ("year", "runtime_seconds"):
        return int(value)
    if field == "series":
        return {"name": " ".join(str(value["name"]).split()), "position": value.get("position"),
                "asin": value.get("asin")}
    return " ".join(str(value).split())


def _held(media: Media) -> bool:
    """A copy is filed on disk under this media's current title and authors."""
    return any(copy.folder for copy in media.copies)


def _current_value(session: Session, media: Media, field: str) -> Any:
    if field == "series":
        primary = next((entry for entry in media.series_memberships if entry.is_primary), None)
        return {"name": primary.series.name, "position": primary.position} if primary else None
    if field in COLUMNS:
        return fields.current(media, field)
    latest = history.latest_value(session, media.id, field)
    return (latest.attributes or {}).get("value") if latest is not None else None


def choose_media(
    session: Session,
    media_id: int,
    *,
    claims: Sequence[FieldClaim] | None = None,
    described: Sequence[FieldClaim] | None = None,
    scores: Mapping[tuple[str, str], trust.Trust] | None = None,
    trust_entities: Mapping[tuple[str, str], Entity] | None = None,
    now: datetime | None = None,
) -> list[Choice]:
    """Choose each field of a media from the claims about it. Returns what happened to each field that has a claim, in
    the order title, authors, description, then the fields held only by their chosen value.

    ``claims`` and ``described`` are read from the kept records unless the caller already has them (the nightly job
    reads the whole library once); likewise the trust ``scores``.
    """
    media = media_service.get(session, media_id)
    if claims is None:
        claims = claims_module.collect(session, [media.id]).get(media.id, [])
    if described is None:
        described = claims_module.descriptions(session, [media.id]).get(media.id, [])
    scores = trust.current(session) if scores is None else scores
    trust_entities = trust.entities(session) if trust_entities is None else trust_entities
    by_field: dict[str, list[FieldClaim]] = defaultdict(list)
    for claim in claims:
        by_field[claim.field].append(claim)
    choices: list[Choice] = []
    for field in ("title", "authors", "description", "narrators", "publisher", "year", "runtime_seconds", "series"):
        if field == "description":
            choice = _choose_description(session, media, described, scores, trust_entities, now)
        elif by_field.get(field):
            choice = _choose_field(session, media, field, by_field[field], scores, trust_entities, now)
        else:
            continue
        if choice is not None:
            choices.append(choice)
    return choices


def _rank(claims: Sequence[FieldClaim], field: str, scores: Mapping[tuple[str, str], trust.Trust],
          current_key: Hashable | None):
    """The facts claimed, best first, with each one's confidence and who claims it."""
    by_fact: dict[Hashable, list[FieldClaim]] = defaultdict(list)
    for claim in claims:
        key = facts.fact_key(field, claim.value)
        if key is not None:
            by_fact[key].append(claim)
    values = {claim.source: trust.get(scores, claim.source, field).value for claim in claims}
    confidence = truthfinder.confidences({key: [claim.source for claim in group] for key, group in by_fact.items()},
                                         values, facts.implication(field))
    ranked = sorted(by_fact, key=lambda key: (-round(confidence[key], 9), 0 if key == current_key else 1,
                                              _stable(key)))
    return ranked, by_fact, confidence, values


def _by_trust(group: Sequence[FieldClaim], values: Mapping[str, float]) -> list[FieldClaim]:
    return sorted(group, key=lambda claim: (-values[claim.source], claim.source, claim.ref))


def _names(group: Sequence[FieldClaim]) -> list[str]:
    return list(dict.fromkeys(claim.source for claim in group))


def _choose_field(session: Session, media: Media, field: str, claims: Sequence[FieldClaim],
                  scores: Mapping[tuple[str, str], trust.Trust], trust_entities: Mapping[tuple[str, str], Entity],
                  now: datetime | None) -> Choice | None:
    current = _current_value(session, media, field)
    current_key = facts.fact_key(field, current)
    ranked, by_fact, confidence, values = _rank(claims, field, scores, current_key)
    if not ranked:
        return None
    winner, runner = ranked[0], (ranked[1] if len(ranked) > 1 else None)
    supporters = _by_trust(by_fact[winner], values)
    value = _shown(field, supporters[0].value)
    sources_of = _names(supporters)
    disputed = runner is not None and confidence[winner] - confidence[runner] < MARGIN
    chosen = {"field": field, "value": value, "chosen": True, "supported_by": sorted({c.ref for c in supporters}),
              "sources": sources_of, "disputed": disputed, "confidence": round(confidence[winner], 4),
              "runner_up": None}
    if runner is not None:
        rivals = _by_trust(by_fact[runner], values)
        chosen["runner_up"] = {"value": _shown(field, rivals[0].value), "sources": _names(rivals),
                               "confidence": round(confidence[runner], 4)}
    if field in fields.HELD and fields.member_set(session, media, field):
        return Choice(field, KEPT, current)  # a member typed it: never replaced by a provider (#266)
    if field in COLUMNS and fields.member_set(session, media, field):
        # The member's spelling stands, even where the claims name the same fact ("Way of Kings", "The Way of Kings").
        return Choice(field, UNCHANGED if fields.clean(field, value) == current else KEPT, current)
    if _taken_back(session, media, field, lambda old: facts.fact_key(field, old) == winner):
        return Choice(field, KEPT, current)
    previous = history.latest_value(session, media.id, field)
    prior = (previous.attributes or {}) if previous is not None else {}
    changed = winner != current_key
    if changed and ((field in FILE_NAMING and _held(media)) or (field == "series" and media.series_memberships)):
        waiting = history.waiting_value(session, media.id, field)
        if waiting is None or facts.fact_key(field, waiting.attributes["value"]) != winner:
            _record(session, media, field, dict(chosen, applied=False), previous, supporters, claims,
                    trust_entities, now)
        return Choice(field, WAITING, value, disputed, tuple(sources_of))
    if not changed and not _worth_recording(prior, chosen):
        return Choice(field, UNCHANGED, current, disputed, tuple(sources_of))
    if field in COLUMNS and changed:
        fields.put(media, field, fields.clean(field, value))
        session.flush()
    if field == "series" and changed and not _link(session, media, value):
        return Choice(field, KEPT, current)
    _record(session, media, field, chosen, previous, supporters, claims, trust_entities, now)
    return Choice(field, APPLIED if changed else UNCHANGED, value, disputed, tuple(sources_of))


def _link(session: Session, media: Media, value: Mapping[str, Any]) -> bool:
    """Put a media with no series in the one the claims chose, by the linking rule (#140). A series a member chose is
    never replaced by a provider: this runs only when the media has none. ``False`` if the library does not take it."""
    try:
        series_service.link(session, _SERIES_ACTING, media.id, value["name"], audnexus_asin=value.get("asin"),
                            position=value.get("position"))
    except Refusal:
        return False
    return True


def _worth_recording(prior: Mapping[str, Any], chosen: Mapping[str, Any]) -> bool:
    """A value that stays the same is recorded again only if why it won, or whether it is disputed, has changed."""
    if prior.get("chosen"):
        return (prior.get("supported_by"), prior.get("disputed")) != (chosen["supported_by"], chosen["disputed"])
    return bool(chosen["disputed"])


def _taken_back(session: Session, media: Media, field: str, same: Callable[[Any], bool]) -> bool:
    """A member took a chosen value back with Undo: the library does not choose it again. ``same`` says whether an
    earlier value is the one about to be chosen."""
    return any((entity.attributes or {}).get("chosen") and entity.invalidated_by_id is not None
               and same(entity.attributes.get("value")) for entity in history.all_values(session, media.id, field))


def _record(session: Session, media: Media, field: str, attributes: dict[str, Any], previous: Entity | None,
            supporters: Sequence[FieldClaim], claims: Sequence[FieldClaim],
            trust_entities: Mapping[tuple[str, str], Entity], now: datetime | None) -> None:
    weighed = [trust_entities[(source, field)] for source in _names(claims) if (source, field) in trust_entities]
    credited = [sources.who(source) for source in attributes["sources"]]
    recording.record(
        session, ActivityKind.VALUE_CHOSEN, LIBRARY, through=Through.BACKGROUND, outcome=ActivityOutcome.SUCCEEDED,
        used=[*weighed, *([previous] if previous is not None else [])], services=credited, now=now,
        generated=[NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}", attributes=attributes,
                             derived_from=[previous] if previous is not None else [], attributed_to=credited)])


def _choose_description(session: Session, media: Media, described: Sequence[FieldClaim],
                        scores: Mapping[tuple[str, str], trust.Trust],
                        trust_entities: Mapping[tuple[str, str], Entity], now: datetime | None) -> Choice | None:
    """The most trusted source that has a description (ADR 0008): a source's trust for titles stands for how far the
    library believes it in general."""
    if not described:
        return None
    best = sorted(described, key=lambda claim: (-trust.get(scores, claim.source, "title").value,
                                                -sources.seed(claim.source), claim.source, claim.ref))[0]
    value = fields.clean("description", best.value)
    current = fields.current(media, "description")
    if value is None:
        return None
    if fields.member_set(session, media, "description"):
        return Choice("description", UNCHANGED if value == current else KEPT, current)
    if value == current:
        return Choice("description", UNCHANGED, current, sources=(best.source,))
    if _taken_back(session, media, "description", lambda old: fields.clean("description", old) == value):
        return Choice("description", KEPT, current)
    previous = history.latest_value(session, media.id, "description")
    fields.put(media, "description", value)
    session.flush()
    chosen = {"field": "description", "value": value, "chosen": True, "supported_by": [best.ref],
              "sources": [best.source], "disputed": False, "runner_up": None}
    _record(session, media, "description", chosen, previous, [best], [best], trust_entities, now)
    return Choice("description", APPLIED, value, False, (best.source,))


__all__ = ["APPLIED", "COLUMNS", "Choice", "KEPT", "LIBRARY", "MARGIN", "UNCHANGED", "WAITING", "choose_media"]
