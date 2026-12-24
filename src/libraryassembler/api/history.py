"""The History endpoint's answers (#158). Admin keys only."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..members.roles import Area, require
from ..members.service import Acting
from ..provenance.history import HistoryItem, log, parse_filters
from .schemas import HistoryItemOut, HistoryPage, HistoryQuery, PageParams, PersonOut


def _person(person) -> PersonOut | None:
    return PersonOut(kind=person.kind, name=person.name, reference=person.reference) if person else None


def render(item: HistoryItem) -> HistoryItemOut:
    return HistoryItemOut(
        id=item.activity_id, kind=item.kind, started_at=item.started_at.isoformat(),
        ended_at=item.ended_at.isoformat() if item.ended_at else None, outcome=item.outcome, through=item.through,
        by=item.by, responsible=_person(item.responsible), key=_person(item.key),
        services=[_person(service) for service in item.services], reason_code=item.reason_code, reason=item.reason)


def listing(session: Session, acting: Acting, query: HistoryQuery) -> HistoryPage:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    filters = parse_filters({"member": query.member, "kind": query.kind, "since": query.since, "until": query.until,
                             "media": query.media})
    page = log(session, filters, PageParams(limit=query.limit, cursor=query.cursor))
    return HistoryPage(items=[render(item) for item in page.items], next_cursor=page.next_cursor)


__all__ = ["listing", "render"]
