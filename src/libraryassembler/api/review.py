"""The review queue's answers (slice 6, #262): the same service the Review page calls."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion import review
from ..ingestion import service as ingestion
from ..ingestion.models import Item, ItemState
from ..members.service import Acting
from .arrivals import render_item
from .paging import paginate
from .schemas import (PageParams, ReviewCandidateOut, ReviewCellOut, ReviewDetailOut, ReviewEnterIn, ReviewItemOut,
                      ReviewLeaveIn, ReviewPage)


def _out(item: Item) -> ReviewItemOut:
    base = render_item(item)
    return ReviewItemOut(id=item.id, arrival_id=item.arrival_id, label=item.label, kind=item.kind, format=item.format,
                         state=item.state, reason_code=item.reason_code, reason=ingestion.reason_sentence(item),
                         media_id=item.media_id, files=[file.path for file in base.files], evidence=item.evidence)


def listing(session: Session, params: PageParams) -> ReviewPage:
    rows, cursor = paginate(session, select(Item.id).where(Item.state == ItemState.IN_REVIEW.value), [Item.id], params)
    found = {item.id: item for item in session.scalars(select(Item).where(Item.id.in_([row.id for row in rows])))}
    return ReviewPage(items=[_out(found[row.id]) for row in rows], next_cursor=cursor)


def one(session: Session, acting: Acting, item_id: int, text: str | None = None) -> ReviewDetailOut:
    shown = review.view(session, acting, item_id, text=text)
    return ReviewDetailOut(
        item=_out(shown.item), open=shown.open, note=shown.note, grab_id=shown.grab_id,
        file=[{"field": label, "value": value} for label, value in shown.file],
        candidates=[ReviewCandidateOut(
            token=candidate.token, provider=candidate.provider, title=candidate.title, authors=candidate.authors,
            matches=candidate.matches, total=candidate.total, warning=candidate.warning,
            cells=[ReviewCellOut(field=cell.field, label=cell.label, file=cell.file, candidate=cell.candidate,
                                 judged=cell.judged) for cell in candidate.cells])
            for candidate in shown.candidates])


def confirm(session: Session, acting: Acting, item_id: int, token: str) -> ReviewItemOut:
    return _out(review.confirm(session, acting, item_id, token))


def pick(session: Session, acting: Acting, item_id: int, media_id: int) -> ReviewItemOut:
    return _out(review.pick(session, acting, item_id, media_id))


def replace(session: Session, acting: Acting, item_id: int) -> ReviewItemOut:
    return _out(review.replace(session, acting, item_id))


def enter(session: Session, acting: Acting, item_id: int, body: ReviewEnterIn) -> ReviewItemOut:
    return _out(review.enter(session, acting, item_id, body.title, body.authors))


def leave(session: Session, acting: Acting, item_id: int, body: ReviewLeaveIn) -> ReviewItemOut:
    return _out(review.leave(session, acting, item_id, block_release=body.block_release))


def undo(session: Session, acting: Acting, item_id: int) -> ReviewItemOut:
    return _out(review.undo_decision(session, acting, item_id))


__all__ = ["confirm", "enter", "leave", "listing", "one", "pick", "replace", "undo"]
