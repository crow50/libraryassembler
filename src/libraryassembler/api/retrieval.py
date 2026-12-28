"""The retrieval endpoints' answers: wanted, requests, interactive search, grabs, the blocklist and connection health
(slice 8, #205). Thin: each calls the service the pages call."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..finding import getting
from ..library import fields
from ..library.models import Media
from ..members.service import Acting
from ..retrieval import grabs, health, judge, wanted
from ..retrieval.models import BlocklistEntry, Grab
from . import media as media_api
from .paging import paginate
from .schemas import (BlockedOut, BlocklistPage, CandidateOut, ConnectionOut, ConnectionsOut, GrabIn, GrabOut, GrabPage,
                      PageParams, RequestIn, RequestOut, RequestResultOut, SearchOut, WantedOut, WantedPage)


def request(session: Session, acting: Acting, body: RequestIn) -> RequestOut:
    if body.formats is not None or body.work:
        record = getting.record_of(title=body.title, authors=body.authors, work=body.work, isbn=body.isbn,
                                   asin=body.asin, series=body.series, series_position=body.series_position,
                                   series_key=body.series_key)
        got = getting.get_work(session, acting, record, body.formats or [body.kind or ""])
        session.flush()
        results = [RequestResultOut(kind=one.kind, result=one.result, media=media_api.render(one.media, session),
                                    notes=one.notes) for one in got]
        return RequestOut(result=results[0].result, media=results[0].media, results=results)
    found, what = wanted.request_media(session, acting, kind=body.kind or "", title=body.title, authors=body.authors,
                                       isbn=body.isbn, asin=body.asin)
    return RequestOut(result=what, media=media_api.render(found, session))


def _wanted(session: Session, media: Media) -> WantedOut:
    state = wanted.state_of(session, media)
    return WantedOut(media=media_api.render(media), state=state.code, label=state.label, detail=state.detail,
                     progress=state.progress, grab_id=state.grab.id if state.grab else None)


def wanted_list(session: Session, params: PageParams) -> WantedPage:
    rows, cursor = paginate(session, select(Media.id).where(Media.wanted.is_(True), Media.merged_into_id.is_(None)),
                            [Media.id], params)
    found = {item.id: item for item in session.scalars(select(Media).where(Media.id.in_([row.id for row in rows])))}
    return WantedPage(items=[_wanted(session, found[row.id]) for row in rows], next_cursor=cursor)


def want(session: Session, acting: Acting, media_id: int, on: bool) -> WantedOut:
    media = fields.edit(session, acting, media_id, {"wanted": on})
    return _wanted(session, media)


def search(session: Session, acting: Acting, media_id: int, replace_copy_id: int | None = None) -> SearchOut:
    found = wanted.interactive(session, acting, media_id, replace_copy_id=replace_copy_id)
    return SearchOut(
        candidates=[CandidateOut(
            release_id=row.release.id, title=row.release.title, indexer=row.judged.indexer.name,
            protocol=row.release.protocol, size=row.release.size, seeders=row.release.seeders,
            accepted=row.judged.accepted, upgrade=row.upgrade,
            reason_code=row.judged.rejection.code if row.judged.rejection else None,
            reason=row.judged.rejection.sentence if row.judged.rejection else None) for row in found.rows],
        notes=[f"{item.name} {said}" for item, said in found.notes])


def _grab(attempt: Grab) -> GrabOut:
    why = reasons.sentence(attempt.reason_code, attempt.reason_details or {}) if attempt.reason_code else None
    return GrabOut(
        id=attempt.id, media_id=attempt.media_id, release_id=attempt.release_id, release=attempt.release.title,
        protocol=attempt.release.protocol, client=attempt.client.name if attempt.client else None,
        state=attempt.state, held=attempt.held, reason_code=attempt.reason_code, reason=why, forced=attempt.forced,
        intent=attempt.intent, progress=attempt.last_progress, created_at=attempt.created_at.isoformat(),
        finished_at=attempt.finished_at.isoformat() if attempt.finished_at else None)


def pick(session: Session, acting: Acting, media_id: int, body: GrabIn) -> GrabOut:
    return _grab(wanted.pick(session, acting, media_id, body.release_id, force=body.force,
                             replace_copy_id=body.replace_copy_id))


def grab_list(session: Session, params: PageParams) -> GrabPage:
    rows, cursor = paginate(session, select(Grab.id), [Grab.id], params, descending=True)
    found = {item.id: item for item in session.scalars(select(Grab).where(Grab.id.in_([row.id for row in rows])))}
    return GrabPage(items=[_grab(found[row.id]) for row in rows], next_cursor=cursor)


def grab_one(session: Session, grab_id: int) -> GrabOut:
    return _grab(grabs.get(session, grab_id))


def cancel(session: Session, acting: Acting, grab_id: int) -> GrabOut:
    return _grab(grabs.cancel(session, acting, grab_id))


def mark_failed(session: Session, acting: Acting, grab_id: int, note: str | None) -> GrabOut:
    return _grab(grabs.mark_failed(session, acting, grab_id, note=note))


def _blocked(entry: BlocklistEntry) -> BlockedOut:
    return BlockedOut(id=entry.id, release_name=entry.release_name, reason_code=entry.reason_code,
                      reason=judge.sentence_of(entry), blocked_by=entry.blocked_by,
                      created_at=entry.created_at.isoformat(),
                      removed_at=entry.removed_at.isoformat() if entry.removed_at else None)


def blocklist(session: Session, params: PageParams) -> BlocklistPage:
    rows, cursor = paginate(session, select(BlocklistEntry.id), [BlocklistEntry.id], params, descending=True)
    found = {item.id: item for item in session.scalars(
        select(BlocklistEntry).where(BlocklistEntry.id.in_([row.id for row in rows])))}
    return BlocklistPage(items=[_blocked(found[row.id]) for row in rows], next_cursor=cursor)


def unblock(session: Session, acting: Acting, entry_id: int) -> BlockedOut:
    return _blocked(judge.unblock(session, acting, entry_id))


def connections_health(session: Session) -> ConnectionsOut:
    items = health.connections_of(session)
    return ConnectionsOut(items=[ConnectionOut(kind=item.kind, name=item.name, ok=item.ok, state=item.state,
                                               reason_code=item.reason_code, reason=item.reason, detail=item.detail)
                                 for item in items], problems=health.problems(session))


__all__ = ["blocklist", "cancel", "connections_health", "grab_list", "grab_one", "pick", "request", "search",
           "unblock", "wanted_list", "want"]
