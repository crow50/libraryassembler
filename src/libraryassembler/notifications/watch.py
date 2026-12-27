"""What the worker notices and tells about (spec 4.13).

Each watcher looks at the library's own state and queues one message for a change it has not told about yet, noting
that it has in ``Seen``, so a restart repeats nothing. Nothing in the places that do the work calls the queue: the
notifications sit beside them, and a notification that fails cannot fail a placement or a grab. The first round after
the feature exists only notes what is there (the baseline), so adding a target never replays history.

One message per arrival (a series pack is one) and one per follow's catch-up batch. No digests, no images.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..follows.models import EntryState, Follow, FollowEntry
from ..ingestion import service as ingestion
from ..ingestion.models import Arrival, ItemState
from ..library.models import Media, RecycledCopy
from ..retrieval.indexers import BACKOFF
from ..retrieval.models import DownloadClient, Grab, Indexer, Release, SearchStatus, State
from . import service
from .events import Event
from .models import Seen

#: How far back an arrival is looked at; older ones were told about, or never will be.
WINDOW = timedelta(days=30)


class _Round:
    def __init__(self, session: Session, now: datetime, announce: bool) -> None:
        self.session, self.now, self.announce, self.made = session, now, announce, 0

    def noted(self, key: str) -> str | None:
        found = self.session.get(Seen, key)
        return found.value if found is not None else None

    def note(self, key: str, value: str = "") -> None:
        found = self.session.get(Seen, key)
        if found is None:
            self.session.add(Seen(key=key, value=value))
        else:
            found.value = value

    def forget(self, key: str) -> None:
        found = self.session.get(Seen, key)
        if found is not None:
            self.session.delete(found)

    def tell(self, event: Event, title: str, body: str, path: str | None) -> None:
        if self.announce:
            self.made += service.enqueue(self.session, event, title, body, path, now=self.now)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _names(labels: list[str]) -> str:
    shown = ", ".join(f"“{label}”" for label in labels[:2])
    return shown + (f" and {len(labels) - 2} more" if len(labels) > 2 else "")


def _title(session: Session, item) -> str:
    """What a person calls the item: its book's title when it has one, else the file's name."""
    media = session.get(Media, item.media_id) if item.media_id else None
    return media.title if media is not None else item.label


def _arrivals(run: _Round) -> None:
    session = run.session
    seen = {key[len("arrival:"):] for key in session.scalars(select(Seen.key).where(Seen.key.like("arrival:%")))}
    recent = session.scalars(select(Arrival).where(Arrival.created_at >= run.now - WINDOW).order_by(Arrival.id))
    for arrival in recent:
        if str(arrival.id) in seen or not ingestion.is_complete(arrival):
            continue
        run.note(f"arrival:{arrival.id}")
        placed = [item for item in arrival.items if item.state == ItemState.ORGANIZED.value]
        waiting = [item for item in arrival.items if item.state == ItemState.IN_REVIEW.value]
        failed = [item for item in arrival.items if item.state == ItemState.FAILED.value]
        if placed:
            title = "Organized 1 copy" if len(placed) == 1 else f"Organized {len(placed)} copies"
            run.tell(Event.COPY_ORGANIZED, title,
                     f"{_names([_title(session, item) for item in placed])} {'was' if len(placed) == 1 else 'were'} placed in "
                     "the library.", "/activity")
        if waiting:
            first = ingestion.reason_sentence(waiting[0]) or "It needs a look."
            run.tell(Event.REVIEW_NEEDED, f"{_plural(len(waiting), 'item')} to look at",
                     f"{_names([_title(session, item) for item in waiting])}: {first}", "/activity")
        if failed:
            first = ingestion.reason_sentence(failed[0]) or "It could not be organized."
            run.tell(Event.NEEDS_ATTENTION, f"{_plural(len(failed), 'item')} failed",
                     f"{_names([_title(session, item) for item in failed])}: {first}", "/activity")


def _attention(run: _Round) -> None:
    session = run.session
    stuck = session.scalars(select(SearchStatus).where(SearchStatus.attention_code.is_not(None)))
    present = set()
    for status in stuck:
        if status.attention_code is None:
            continue
        key = f"attention:{status.media_id}"
        present.add(key)
        if run.noted(key) == status.attention_code:
            continue
        run.note(key, status.attention_code)
        media = session.get(Media, status.media_id)
        run.tell(Event.NEEDS_ATTENTION, f"Needs attention: {media.title if media else 'a book'}",
                 reasons.sentence(status.attention_code, status.attention_details or {}),
                 f"/media/{status.media_id}")
    for key in session.scalars(select(Seen.key).where(Seen.key.like("attention:%"))):
        if key not in present:
            run.forget(key)


def _bad(connection: Indexer | DownloadClient) -> bool:
    """Off, or (an indexer) paused at the 24-hour step. A short pause is not worth a message."""
    if connection.state == State.OFF.value:
        return True
    return (connection.state == State.PAUSED.value and isinstance(connection, Indexer)
            and connection.backoff_step >= len(BACKOFF) - 1)


def _connections(run: _Round) -> None:
    session = run.session
    found = [("indexer", item) for item in session.scalars(select(Indexer))]
    found += [("client", item) for item in session.scalars(select(DownloadClient))]
    for kind, item in found:
        key = f"connection:{kind}:{item.id}"
        now_state = "bad" if _bad(item) else "ok"
        before = run.noted(key)
        if before == now_state:
            continue
        run.note(key, now_state)
        if before is None and now_state == "ok":
            continue
        if now_state == "bad":
            why = (reasons.sentence(item.reason_code, item.reason_details or {}) if item.reason_code
                   else f"{item.name} is not working.")
            run.tell(Event.CONNECTION_OFF, f"{item.name} is off", why, "/settings/health")
        else:
            run.tell(Event.CONNECTION_BACK, f"{item.name} is back", f"{item.name} is working again.",
                     "/settings/health")


def _suggestions(run: _Round) -> None:
    session = run.session
    waiting = session.scalars(select(FollowEntry).where(FollowEntry.state == EntryState.SUGGESTED.value)
                              .order_by(FollowEntry.id)).all()
    fresh: dict[int, list[FollowEntry]] = {}
    for entry in waiting:
        if run.noted(f"follow_entry:{entry.id}") is None:
            fresh.setdefault(entry.follow_id, []).append(entry)
    for follow_id, entries in fresh.items():
        for entry in entries:
            run.note(f"follow_entry:{entry.id}")
        follow = session.get(Follow, follow_id)
        name = follow.name if follow else "a follow"
        run.tell(Event.FOLLOW_SUGGESTION, f"{_plural(len(entries), 'suggestion')} from {name}",
                 f"{_names([entry.title for entry in entries])} may be worth getting.", f"/follows/{follow_id}")


def _grabs(run: _Round) -> None:
    session = run.session
    for grab in session.scalars(select(Grab).where(Grab.created_at >= run.now - WINDOW).order_by(Grab.id)):
        key = f"grab:{grab.id}"
        if run.noted(key) is not None:
            continue
        run.note(key)
        release = session.get(Release, grab.release_id)
        media = session.get(Media, grab.media_id)
        run.tell(Event.GRAB_SENT, f"Sent: {media.title if media else 'a book'}",
                 f"“{(release.title if release else 'A release')[:120]}” was handed to the download client.",
                 f"/media/{grab.media_id}")


def _recycled(run: _Round) -> None:
    session = run.session
    for removed in session.scalars(select(RecycledCopy).where(RecycledCopy.removed_at >= run.now - WINDOW)
                                   .order_by(RecycledCopy.id)):
        key = f"recycled:{removed.id}"
        if run.noted(key) is not None:
            continue
        run.note(key)
        media = session.get(Media, removed.media_id)
        run.tell(Event.COPY_RECYCLED, f"Moved to the recycle area: {media.title if media else 'a copy'}",
                 "A copy was removed from the library. It can be restored until its retention is over.",
                 "/recycle")


def scan(session: Session, now: datetime | None = None) -> int:
    """One round of noticing. Returns how many messages were queued."""
    when = now or datetime.now(timezone.utc)
    first = session.get(Seen, "baseline") is None
    run = _Round(session, when, announce=not first)
    for watcher in (_arrivals, _attention, _connections, _suggestions, _grabs, _recycled):
        watcher(run)
    if first:
        run.note("baseline")
    session.flush()
    return run.made
