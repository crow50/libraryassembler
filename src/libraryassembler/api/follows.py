"""The follows endpoints' answers (slice 10, #245): the same service the Follows page calls."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..follows import service
from ..follows.models import Follow, FollowEntry
from ..library.models import AUTHOR_SEPARATOR
from ..members.service import Acting
from . import media as media_api
from .schemas import (AcceptOut, AuthorCandidateOut, AuthorCandidatePage, BackfillDone, BackfillOut,
                      BackfillPartOut, FollowEntryOut, FollowIn, FollowOut, FollowPage, FollowPatch,
                      RequestResultOut, SeriesGetPartOut, SuggestionPage, SyncOut)


def entry_out(entry: FollowEntry) -> FollowEntryOut:
    return FollowEntryOut(id=entry.id, work=entry.work, title=entry.title,
                          authors=[name for name in entry.authors.split(AUTHOR_SEPARATOR) if name],
                          position=entry.position, year=entry.year, origin=entry.origin, state=entry.state,
                          reason=entry.reason)


def follow_out(session: Session, follow: Follow, *, entries: bool = False) -> FollowOut:
    return FollowOut(
        id=follow.id, target=follow.target, provider_key=follow.provider_key, name=follow.name,
        formats=list(follow.formats), mode=follow.mode, state=follow.state, created_by=follow.created_by,
        last_synced_at=follow.last_synced_at.isoformat() if follow.last_synced_at else None,
        last_sync_ok=follow.last_sync_ok, last_sync_note=follow.last_sync_note,
        suggestions=len(service.suggestions(session, follow)),
        entries=[entry_out(entry) for entry in service.entries(follow)] if entries else None)


def listing(session: Session) -> FollowPage:
    return FollowPage(items=[follow_out(session, follow) for follow in service.listing(session)])


def one(session: Session, follow_id: int) -> FollowOut:
    return follow_out(session, service.get(session, follow_id), entries=True)


def create(session: Session, acting: Acting, body: FollowIn) -> FollowOut:
    if body.target == "author":
        made = service.follow_author(session, acting, body.key, body.name or "", formats=body.formats, mode=body.mode)
    else:
        made = service.follow_series(session, acting, body.key, formats=body.formats, mode=body.mode)
    return follow_out(session, made, entries=True)


def patch(session: Session, acting: Acting, follow_id: int, body: FollowPatch) -> FollowOut:
    return follow_out(session, service.update(session, acting, follow_id, mode=body.mode, formats=body.formats))


def candidates(session: Session, name: str) -> AuthorCandidatePage:
    return AuthorCandidatePage(items=[
        AuthorCandidateOut(key=hit.key, name=hit.name, work_count=hit.work_count, top_work=hit.top_work)
        for hit in service.candidates(session, name)])


def sync(session: Session, acting: Acting, follow_id: int) -> SyncOut:
    done = service.sync(session, acting, follow_id)
    return SyncOut(ok=done.ok, new=done.new, wanted=done.wanted, suggested=done.suggested, summary=done.say,
                   follow=follow_out(session, done.follow))


def pause(session: Session, acting: Acting, follow_id: int, on: bool) -> FollowOut:
    return follow_out(session, service.pause(session, acting, follow_id, on))


def unfollow(session: Session, acting: Acting, follow_id: int) -> FollowOut:
    return follow_out(session, service.unfollow(session, acting, follow_id))


def suggestions(session: Session) -> SuggestionPage:
    return SuggestionPage(items=[entry_out(entry) for entry in service.suggestions(session)])


def accept(session: Session, acting: Acting, entry_id: int, formats: list[str] | None) -> AcceptOut:
    got = service.accept(session, acting, entry_id, formats)
    session.flush()
    return AcceptOut(results=[RequestResultOut(kind=one.kind, result=one.result,
                                               media=media_api.render(one.media, session), notes=one.notes)
                              for one in got])


def dismiss(session: Session, acting: Acting, entry_id: int) -> FollowEntryOut:
    return entry_out(service.dismiss(session, acting, entry_id))


def backfill_plan(session: Session, follow_id: int) -> BackfillOut:
    return BackfillOut(parts=[BackfillPartOut(kind=part.kind, to_get=[entry_out(entry) for entry in part.to_get],
                                              held=len(part.held), already_wanted=len(part.wanted))
                              for part in service.backfill_plan(session, follow_id)])


def backfill(session: Session, acting: Acting, follow_id: int) -> BackfillDone:
    made = service.backfill(session, acting, follow_id)
    return BackfillDone(parts=[SeriesGetPartOut(kind=kind, queued=count, held=0, already_wanted=0,
                                                want_list_id=list_id) for kind, count, list_id in made])


__all__ = ["accept", "backfill", "backfill_plan", "candidates", "create", "dismiss", "follow_out", "listing", "one",
           "patch", "pause", "suggestions", "sync", "unfollow"]
