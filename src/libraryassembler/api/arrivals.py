"""The arrival endpoints' answers (#148)."""
from __future__ import annotations

from collections.abc import Iterable
from typing import BinaryIO

from sqlalchemy.orm import Session

from ..members.service import Acting

from ..ingestion import identify, organize, service, undo
from ..ingestion.models import Arrival
from .schemas import ArrivalOut, ArrivalPage, ItemFileOut, ItemOut, PageParams


def render_item(item) -> ItemOut:
    return ItemOut(id=item.id, state=item.state, label=item.label, kind=item.kind, format=item.format,
                   reason_code=item.reason_code, reason=service.reason_sentence(item), media_id=item.media_id,
                   copy_id=item.copy_id,
                   files=[ItemFileOut(path=file.path, role=file.role, size=file.size, sha256=file.content_hash)
                          for file in item.files])


def render(arrival: Arrival) -> ArrivalOut:
    return ArrivalOut(
        id=arrival.id, kind=arrival.kind, source=arrival.source, created_at=arrival.created_at.isoformat(),
        complete=service.is_complete(arrival), items=[render_item(item) for item in arrival.items])


def listing(session: Session, params: PageParams) -> ArrivalPage:
    arrivals, cursor = service.recent(session, params)
    return ArrivalPage(items=[render(arrival) for arrival in arrivals], next_cursor=cursor)


def one(session: Session, arrival_id: int) -> ArrivalOut:
    return render(service.get(session, arrival_id))


def upload(session: Session, acting: Acting, kind: str, files: Iterable[tuple[str, BinaryIO]]) -> ArrivalOut:
    """Bring files in as the Upload page does: receive them, identify what they are and place what is identified."""
    arrival = service.receive_upload(session, acting, kind, files)
    identify.identify_arrival(session, acting, arrival)
    organize.organize_arrival(session, acting, arrival)
    return one(session, arrival.id)


def undo_arrival(session: Session, acting: Acting, arrival_id: int) -> ArrivalOut:
    undo.undo_arrival(session, acting, arrival_id)
    return one(session, arrival_id)


def undo_copy(session: Session, acting: Acting, copy_id: int) -> ItemOut:
    return render_item(undo.undo_copy(session, acting, copy_id))


__all__ = ["listing", "one", "render", "undo_arrival", "undo_copy", "upload"]
