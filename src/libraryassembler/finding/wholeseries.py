"""Get all of a series, as ebooks, audiobooks or both (#232).

``plan`` says what a confirmation would do: for each format, the books that would be wanted and the ones skipped
because they are already held or wanted. Nothing is wanted by a plan. ``confirm`` makes **one want list per format**
(a list holds one kind) whose entries are the books to get, confirms it, and records that the whole series is wanted
in that format (``SeriesWant``): the paced queue then wants five a round in reading order, each made by ``getting``
(one ISBN, the work, the series). A second Get all adds only what is new.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..library import series as series_service
from ..library.models import SeriesWant
from ..members.service import Acting
from ..refusal import Refusal
from ..wantlists import queue
from ..wantlists import service as wantlists
from . import getting, search

NAMES = {search.BOOK: "ebooks", search.AUDIOBOOK: "audiobooks"}


@dataclass(frozen=True, slots=True)
class Part:
    """What Get all would do in one format."""

    kind: str
    to_get: list[search.Hit] = field(default_factory=list)
    held: list[search.Hit] = field(default_factory=list)
    wanted: list[search.Hit] = field(default_factory=list)

    @property
    def noun(self) -> str:
        return NAMES[self.kind]


@dataclass(frozen=True, slots=True)
class Plan:
    group: search.Group
    parts: list[Part]

    @property
    def nothing(self) -> bool:
        return not any(part.to_get for part in self.parts)


def plan(session: Session, acting: Acting, series_key: str, formats: list[str], *, refresh: bool = False,
         now: datetime | None = None) -> Plan:
    """What getting the whole series in these formats would do. Refuses (``media_kind_invalid``,
    ``series_not_listed``); raises ``ProviderUnavailable`` when the provider did not answer."""
    kinds = getting.clean_formats(formats)
    group = search.series_group(session, acting, series_key, refresh=refresh, now=now)
    if group is None:
        raise Refusal("series_not_listed", {"name": series_key})
    parts = []
    for kind in kinds:
        part = Part(kind)
        for hit in group.hits:
            state = hit.state(kind)
            (part.held if state.held else part.wanted if state.wanted else part.to_get).append(hit)
        parts.append(part)
    return Plan(group, parts)


def confirm(session: Session, acting: Acting, series_key: str, formats: list[str], *, now: datetime | None = None
            ) -> list[tuple[Part, int | None]]:
    """Want every book of the series not yet held or wanted, in each format. Returns each part with the id of the want
    list made for it (``None`` where nothing was left to add). Refuses (``series_not_listed``, and
    ``series_nothing_to_get`` when every format has nothing left)."""
    when = now or datetime.now(timezone.utc)
    found = plan(session, acting, series_key, formats, now=when)
    if found.nothing:
        raise Refusal("series_nothing_to_get", {"name": found.group.name,
                                                "formats": " and ".join(part.noun for part in found.parts)})
    series = series_service.ensure(session, found.group.name, found.group.key)
    made: list[tuple[Part, int | None]] = []
    for part in found.parts:
        if not part.to_get:
            made.append((part, None))
            continue
        want_list = wantlists.create_from_records(
            session, acting, part.kind, [hit.record for hit in part.to_get],
            f"{found.group.name} ({part.noun})", series=found.group.key)
        queue.confirm(session, acting, want_list.id, now=when)
        known = select(SeriesWant.id).where(SeriesWant.series_id == series.id, SeriesWant.kind == part.kind)
        if session.scalar(known) is None:
            who = acting.actor.responsible
            session.add(SeriesWant(series_id=series.id, kind=part.kind, created_by_id=acting.member_id,
                                   created_by=who.name, created_at=when))
        made.append((part, want_list.id))
    session.flush()
    return made


def wanted_kinds(session: Session, series_id: int) -> list[str]:
    """The formats the whole of this series is wanted in."""
    return [row.kind for row in session.scalars(select(SeriesWant).where(SeriesWant.series_id == series_id)
                                                .order_by(SeriesWant.kind))]


__all__ = ["NAMES", "Part", "Plan", "confirm", "plan", "wanted_kinds"]
