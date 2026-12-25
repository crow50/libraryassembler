"""The lookup and refresh endpoints' answers (#142)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..members.service import Acting
from ..metadata import service
from ..metadata.providers import Record
from . import media as media_api
from .schemas import IdentifierOut, LookupOut, LookupQuery, RecordOut, RefreshIn, RefreshOut


def record_out(record: Record) -> RecordOut:
    return RecordOut(provider=record.provider, title=record.title, authors=record.authors,
                     description=record.description, year=record.year, publisher=record.publisher,
                     narrators=record.narrators, runtime_seconds=record.runtime_seconds, series=record.series,
                     series_position=record.series_position,
                     identifiers=[IdentifierOut(scheme=scheme, value=value) for scheme, value in record.identifiers])


def lookup(session: Session, acting: Acting, query: LookupQuery) -> LookupOut:
    found = service.find(session, acting, isbn=query.isbn, asin=query.asin, title=query.title or "",
                         authors=query.authors or "", refresh=query.refresh)
    return LookupOut(records=[record_out(record) for record in found.records], from_cache=found.from_cache)


def refresh(session: Session, acting: Acting, media_id: int, body: RefreshIn) -> RefreshOut:
    done = service.refresh_media(session, acting, media_id, refresh=body.refresh)
    return RefreshOut(media=media_api.render(done.media), found=done.found, provider=done.provider,
                      applied=done.applied, kept=done.kept, unchanged=done.unchanged, waiting=done.waiting,
                      from_cache=done.from_cache, summary=done.say())


__all__ = ["lookup", "record_out", "refresh"]
