"""The want list endpoints' answers (slice 9, #218). Thin: each calls the service the pages call."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..library.models import AUTHOR_SEPARATOR
from ..members.service import Acting
from ..metadata.providers import Record
from ..refusal import Refusal
from ..wantlists import queue, service
from ..wantlists.models import WantList, WantListEntry
from .paging import paginate
from .schemas import (CandidateRecordOut, ConfirmOut, EntryQuery, PageParams, WantEntryOut, WantEntryPage, WantListIn,
                      WantListOut, WantListPage)


def render(session: Session, want_list: WantList) -> WantListOut:
    found = service.summary(session, want_list.id)
    return WantListOut(
        id=want_list.id, name=want_list.name, kind=want_list.kind, source=want_list.source, state=want_list.state,
        created_by=want_list.created_by, created_at=want_list.created_at.isoformat(), counts=found.counts,
        total=found.total, looked_at=found.looked_at, confirmable=found.confirmable, queued=found.queued,
        open=found.open)


def _entry(entry: WantListEntry) -> WantEntryOut:
    candidates = []
    for item in entry.candidates:
        record = Record.from_json(item)
        candidates.append(CandidateRecordOut(provider=record.provider, title=record.title, authors=record.authors,
                                             year=record.year, isbn=record.isbn, asin=record.asin))
    other = entry.alternative
    return WantEntryOut(
        id=entry.id, position=entry.position, raw=entry.raw, title=entry.title,
        authors=[name for name in entry.authors.split(AUTHOR_SEPARATOR) if name], isbn=entry.isbn, asin=entry.asin,
        bucket=entry.bucket, state=entry.state, candidates=candidates, media_id=entry.media_id,
        reason_code=entry.reason_code, reason=service.reason_sentence(entry),
        alternative=f"“{other['title']}” by {', '.join(other['authors'])}" if other else None)


def create(session: Session, acting: Acting, body: WantListIn) -> WantListOut:
    if body.csv is not None and body.text is not None:
        raise Refusal("wantlist_csv_mapping", {"problem": "gives both text and a CSV; give one"})
    if body.csv is not None:
        made = service.create_from_csv(session, acting, body.kind, body.csv, body.roles, body.name)
    else:
        made = service.create_from_text(session, acting, body.kind, body.text or "", body.name)
    return render(session, made)


def listing(session: Session, params: PageParams) -> WantListPage:
    rows, cursor = paginate(session, select(WantList.id), [WantList.id], params, descending=True)
    found = {one.id: one for one in session.scalars(select(WantList).where(WantList.id.in_([r.id for r in rows])))}
    return WantListPage(items=[render(session, found[row.id]) for row in rows], next_cursor=cursor)


def one(session: Session, list_id: int) -> WantListOut:
    return render(session, service.get(session, list_id))


def entries(session: Session, list_id: int, query: EntryQuery) -> WantEntryPage:
    service.get(session, list_id)
    found, cursor = service.entries(session, list_id, bucket=query.bucket, params=query)
    return WantEntryPage(items=[_entry(item) for item in found], next_cursor=cursor)


def confirm(session: Session, acting: Acting, list_id: int) -> ConfirmOut:
    queued = queue.confirm(session, acting, list_id)
    return ConfirmOut(queued=queued, list=one(session, list_id))


def discard_list(session: Session, acting: Acting, list_id: int) -> WantListOut:
    return render(session, queue.discard_list(session, acting, list_id))


def choose(session: Session, acting: Acting, list_id: int, entry_id: int, index: int) -> WantEntryOut:
    return _entry(queue.choose(session, acting, list_id, entry_id, index))


def add_anyway(session: Session, acting: Acting, list_id: int, entry_id: int) -> WantEntryOut:
    return _entry(queue.add_anyway(session, acting, list_id, entry_id))


def discard(session: Session, acting: Acting, list_id: int, entry_id: int) -> WantEntryOut:
    return _entry(queue.discard(session, acting, list_id, entry_id))


def rematch(session: Session, acting: Acting, list_id: int, entry_id: int, text: str | None) -> WantEntryOut:
    return _entry(queue.rematch(session, acting, list_id, entry_id, text=text))


__all__ = ["add_anyway", "choose", "confirm", "create", "discard", "discard_list", "entries", "listing", "one",
           "rematch", "render"]
