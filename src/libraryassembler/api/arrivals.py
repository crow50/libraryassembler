"""The arrival endpoints' answers (#148)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..ingestion import service
from ..ingestion.models import Arrival
from .schemas import ArrivalOut, ArrivalPage, ItemFileOut, ItemOut, PageParams


def render(arrival: Arrival) -> ArrivalOut:
    return ArrivalOut(
        id=arrival.id, kind=arrival.kind, source=arrival.source, created_at=arrival.created_at.isoformat(),
        complete=service.is_complete(arrival),
        items=[ItemOut(id=item.id, state=item.state, label=item.label, kind=item.kind, format=item.format,
                       reason_code=item.reason_code, reason=service.reason_sentence(item), media_id=item.media_id,
                       copy_id=item.copy_id,
                       files=[ItemFileOut(path=file.path, role=file.role, size=file.size, sha256=file.content_hash)
                              for file in item.files]) for item in arrival.items])


def listing(session: Session, params: PageParams) -> ArrivalPage:
    arrivals, cursor = service.recent(session, params)
    return ArrivalPage(items=[render(arrival) for arrival in arrivals], next_cursor=cursor)


def one(session: Session, arrival_id: int) -> ArrivalOut:
    return render(service.get(session, arrival_id))


__all__ = ["listing", "one", "render"]
