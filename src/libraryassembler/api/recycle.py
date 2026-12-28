"""The recycle area's endpoints' answers (#189)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion import recycle
from ..library.models import RecycledCopy
from ..members.service import Acting
from .paging import paginate
from .schemas import PageParams, RecycledFileOut, RecycledOut, RecycledPage


def render(session: Session, recycled: RecycledCopy) -> RecycledOut:
    due = recycle.goes_at(session, recycled) if recycled.state == "recycled" else None
    return RecycledOut(
        id=recycled.id, copy_id=recycled.copy_id, media_id=recycled.media_id, kind=recycled.kind,
        format=recycled.format, state=recycled.state, folder=recycled.folder,
        removed_at=recycled.removed_at.isoformat(), goes_at=due.isoformat() if due else None,
        restored_copy_id=recycled.restored_copy_id, reason_code=recycled.reason_code,
        reason=recycle.sentence(recycled),
        files=[RecycledFileOut(role=entry["role"], path=entry["path"], size=entry["size"], sha256=entry["sha256"])
               for entry in recycled.files])


def listing(session: Session, params: PageParams) -> RecycledPage:
    rows, cursor = paginate(session, select(RecycledCopy.id), [RecycledCopy.id], params, descending=True)
    found = {one.id: one for one in session.scalars(select(RecycledCopy).where(
        RecycledCopy.id.in_([row.id for row in rows])))}
    return RecycledPage(items=[render(session, found[row.id]) for row in rows], next_cursor=cursor)


def remove(session: Session, acting: Acting, copy_id: int, get_it_again: bool, block_release: bool = False
           ) -> RecycledOut:
    return render(session, recycle.remove_copy(session, acting, copy_id, get_it_again=get_it_again,
                                               block_release=block_release))


def restore(session: Session, acting: Acting, copy_id: int) -> RecycledOut:
    return render(session, recycle.restore_copy(session, acting, copy_id))


__all__ = ["listing", "remove", "render", "restore"]
