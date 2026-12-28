"""Making, syncing and answering follows (#244, spec 4.11).

* **Making** one is a pick: a series by Open Library's key (from a search result), an author among the authors the
  provider knows by that name. The list the provider gives is kept as the follow's entries, all **back catalogue**: a
  backfill wants them, a sync does not. Open Library gives a year and no date, so "released after it began" is read as
  "not on the list when the follow was made".
* **Syncing** (weekly by default, or on demand) asks the provider again. An entry not seen before is **new**: an
  automatic series follow wants it, any other follow suggests it, and a sync that finds more than ten new entries
  turns them all into suggestions and says so. A provider that is down changes nothing and the follow says it cannot
  sync. A series whose every entry is held ends its follow.
* **Suggestions** are accepted (the entry is got as the formats chosen) or dismissed; a dismissal sticks, by work id and
  by the book's title and author.
* **Backfill** wants the back catalogue through the same paced queue as Get all, after a preview and one confirmation.

Services refuse before they write and never commit.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..finding import getting, search, wholeseries
from ..library.models import AUTHOR_SEPARATOR
from ..members.service import Acting
from ..metadata import service as metadata
from ..metadata.providers import AuthorHit, ProviderUnavailable, Record
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from ..settings import service as settings
from ..wantlists import queue
from ..wantlists import service as wantlists
from . import filters
from .models import EntryState, Follow, FollowEntry, Mode, Origin, State, Target

#: A sync is due this long after the last one.
SYNC_EVERY = timedelta(days=7)
#: A follow that could not sync is tried again this much sooner.
RETRY_AFTER = timedelta(hours=6)
#: More new entries than this in one sync are suggested, never wanted by themselves.
AUTOMATIC_LIMIT = 10
SERIES_KEY = re.compile(r"OL[0-9]{1,12}L")
AUTHOR_KEY = re.compile(r"OL[0-9]{1,12}A")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _record(session: Session, acting: Acting, follow: Follow, step: str, now: datetime, **facts) -> None:
    recording.record(session, ActivityKind.FOLLOW, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=now,
                     generated=[NewEntity(EntityKind.FOLLOW, subject_id=str(follow.id),
                                          attributes={"step": step, "state": follow.state, "target": follow.target,
                                                      "name": follow.name, **facts})])


# --- reads ---------------------------------------------------------------------------------------------------------


def get(session: Session, follow_id: int) -> Follow:
    found = session.get(Follow, follow_id)
    if found is None:
        raise Refusal("follow_not_found", {"follow_id": follow_id})
    return found


def listing(session: Session, *, include_ended: bool = False) -> list[Follow]:
    statement = select(Follow).order_by(Follow.id)
    if not include_ended:
        statement = statement.where(Follow.state != State.ENDED.value)
    return list(session.scalars(statement))


def entries(follow: Follow, *states: str) -> list[FollowEntry]:
    wanted = set(states)
    return sorted((entry for entry in follow.entries if not wanted or entry.state in wanted),
                  key=lambda entry: (entry.position is None, entry.position or 0.0, entry.title.casefold()))


def suggestions(session: Session, follow: Follow | None = None) -> list[FollowEntry]:
    """Entries waiting for a person, of one follow or of every active one."""
    session.flush()
    statement = select(FollowEntry).join(Follow).where(
        FollowEntry.state == EntryState.SUGGESTED.value, Follow.state.in_([State.ACTIVE.value, State.PAUSED.value]))
    if follow is not None:
        statement = statement.where(FollowEntry.follow_id == follow.id)
    return list(session.scalars(statement.order_by(FollowEntry.id)))


def suggestion_count(session: Session) -> int:
    return len(suggestions(session))


# --- making --------------------------------------------------------------------------------------------------------


def _kinds_held(session: Session) -> list[str]:
    """The formats the library already holds: the default of a new follow (every one when it holds none)."""
    from ..library.models import Copy, Media

    held = {kind for (kind,) in session.execute(select(Media.kind).join(Copy).distinct())}
    return [kind for kind in (search.BOOK, search.AUDIOBOOK) if kind in held] or [search.BOOK, search.AUDIOBOOK]


def _entry(follow: Follow, record: Record, origin: Origin, state: EntryState, now: datetime,
           reason: str | None = None) -> FollowEntry:
    return FollowEntry(follow_id=follow.id, work=f"openlibrary:{record.work}", title=record.title[:500],
                       identity=filters.identity(record)[:600], authors=AUTHOR_SEPARATOR.join(record.authors),
                       position=record.series_position, year=record.year, record=record.to_json(),
                       origin=origin.value, state=state.value, reason=reason, updated_at=now)


def _clean_formats(formats: Sequence[str] | None, session: Session) -> list[str]:
    return getting.clean_formats(formats) if formats else _kinds_held(session)


def _clean_mode(mode: str | None, default: Mode) -> str:
    if not mode:
        return default.value
    try:
        return Mode(mode).value
    except ValueError:
        raise Refusal("follow_mode_invalid", {"mode": str(mode)[:20]}) from None


@dataclass(frozen=True, slots=True)
class Got:
    """Get all of a series, and whether it is now followed too: what the page says afterwards."""

    parts: list
    followed: Follow | None
    #: Why a follow that was asked for was not made (already followed, a provider down), or ``None``.
    follow_note: str | None

    def say(self) -> str:
        said = []
        if self.parts:
            counts = "; ".join(f"{len(part.to_get)} {part.noun} to get ({len(part.held)} held, "
                               f"{len(part.wanted)} already wanted)" for part, _ in self.parts)
            said.append(f"Getting all of the series: {counts}. The library wants five at a time, in reading order; "
                        "Wanted shows how far it has got.")
        if self.followed is not None:
            said.append(f"Following “{self.followed.name}”: a book added to it later is wanted by itself.")
        if self.follow_note:
            said.append(self.follow_note)
        return " ".join(said)


def get_and_follow(session: Session, acting: Acting, series_key: str, formats: Sequence[str], *, follow: bool,
                   now: datetime | None = None) -> Got:
    """Want every book of a series not yet held or wanted and, when asked, follow it as well so a book added to the
    series later is wanted by itself, in the same formats. The want is kept whatever happens to the follow: a series
    that is already followed or a provider that does not answer is said, not an error."""
    parts = wholeseries.confirm(session, acting, series_key, list(formats), now=now)
    if not follow:
        return Got(parts, None, None)
    return _follow_too(session, acting, series_key, formats, parts, now)


def follow_only(session: Session, acting: Acting, series_key: str, formats: Sequence[str], *,
                now: datetime | None = None) -> Got:
    """Follow a series that has nothing left to get (every book is held or wanted already)."""
    return _follow_too(session, acting, series_key, formats, [], now)


def _follow_too(session: Session, acting: Acting, series_key: str, formats: Sequence[str], parts: list,
                now: datetime | None) -> Got:
    try:
        return Got(parts, follow_series(session, acting, series_key, formats=formats, now=now), None)
    except Refusal as refusal:
        return Got(parts, None, refusal.detail)
    except ProviderUnavailable as outage:
        return Got(parts, None, f"It was not followed: {outage}")


def follow_series(session: Session, acting: Acting, series_key: str, *, formats: Sequence[str] | None = None,
                  mode: str | None = None, now: datetime | None = None) -> Follow:
    """Follow a series by Open Library's key. Refuses (``follow_exists``, ``series_not_listed``,
    ``follow_unavailable``, ``media_kind_invalid``, ``follow_mode_invalid``); raises ``ProviderUnavailable``."""
    when = now or _now()
    key = series_key.strip().upper()
    if not SERIES_KEY.fullmatch(key):
        raise Refusal("series_not_listed", {"name": series_key[:40]})
    _need_provider(session, "series_works")
    existing = session.scalar(select(Follow).where(Follow.target == Target.SERIES.value, Follow.provider_key == key,
                                                   Follow.state != State.ENDED.value))
    if existing is not None:
        raise Refusal("follow_exists", {"name": existing.name})
    group = search.series_group(session, acting, key, now=when)
    if group is None:
        raise Refusal("series_not_listed", {"name": key})
    follow = _make(session, acting, Target.SERIES, key, group.name, _clean_formats(formats, session),
                   _clean_mode(mode, Mode.AUTOMATIC), when)
    for hit in group.hits:
        if hit.work:
            session.add(_entry(follow, hit.record, Origin.BACKLIST, EntryState.LISTED, when))
    follow.last_synced_at, follow.last_sync_note = when, f"Followed with {len(group.hits)} books on the list."
    session.flush()
    session.refresh(follow)
    _record(session, acting, follow, "followed", when, entries=len(group.hits))
    return follow


def candidates(session: Session, name: str) -> list[AuthorHit]:
    """The authors the provider knows by this name, for a person to pick from. Raises ``ProviderUnavailable``;
    refuses (``follow_unavailable``) when no provider that lists an author's works is switched on."""
    _need_provider(session, "author_works")
    return metadata.find_authors(session, name)


def follow_author(session: Session, acting: Acting, author_key: str, name: str, *,
                  formats: Sequence[str] | None = None, mode: str | None = None,
                  now: datetime | None = None) -> Follow:
    """Follow an author the person picked from ``candidates``. Everything the filter keeps is back catalogue; the
    rest is kept apart with its reason."""
    when = now or _now()
    key = author_key.strip().upper()
    if not AUTHOR_KEY.fullmatch(key) or not name.strip():
        raise Refusal("follow_unavailable", {"why": "the author was not one a provider listed"})
    _need_provider(session, "author_works")
    existing = session.scalar(select(Follow).where(Follow.target == Target.AUTHOR.value, Follow.provider_key == key,
                                                   Follow.state != State.ENDED.value))
    if existing is not None:
        raise Refusal("follow_exists", {"name": existing.name})
    listed = metadata.find_author_works(session, acting, key, now=when).records
    kept, left = filters.keep(listed, name, filters.language_code(str(settings.get(session, "household_language"))))
    follow = _make(session, acting, Target.AUTHOR, key, name.strip(), _clean_formats(formats, session),
                   _clean_mode(mode, Mode.SUGGEST), when)
    for record in kept:
        session.add(_entry(follow, record, Origin.BACKLIST, EntryState.LISTED, when))
    seen = {f"openlibrary:{record.work}" for record in kept}
    for record, why in left:
        work = f"openlibrary:{record.work}"
        if work not in seen:
            seen.add(work)
            session.add(_entry(follow, record, Origin.BACKLIST, EntryState.EXCLUDED, when, why))
    follow.last_synced_at = when
    follow.last_sync_note = f"Followed with {len(kept)} works on the list and {len(left)} left out."
    session.flush()
    session.refresh(follow)
    _record(session, acting, follow, "followed", when, entries=len(kept), left_out=len(left))
    return follow


def _make(session: Session, acting: Acting, target: Target, key: str, name: str, formats: list[str], mode: str,
          when: datetime) -> Follow:
    follow = Follow(target=target.value, provider_key=key, name=name[:300], formats=formats, mode=mode,
                    state=State.ACTIVE.value, created_by_id=acting.member_id, created_by=acting.actor.responsible.name,
                    created_at=when, last_sync_ok=True)
    session.add(follow)
    session.flush()
    return follow


def _need_provider(session: Session, ability: str) -> None:
    if not any(getattr(provider, ability, None) for provider in metadata.enabled(session)):
        raise Refusal("follow_unavailable", {"why": "no metadata provider that lists works is switched on"})


# --- changing ------------------------------------------------------------------------------------------------------


def _live(follow: Follow) -> None:
    if follow.state == State.ENDED.value:
        raise Refusal("follow_ended", {"name": follow.name})


def update(session: Session, acting: Acting, follow_id: int, *, mode: str | None = None,
           formats: Sequence[str] | None = None, now: datetime | None = None) -> Follow:
    """Change a follow's mode or formats. Refuses (``follow_ended``, ``follow_mode_invalid``,
    ``media_kind_invalid``)."""
    follow = get(session, follow_id)
    _live(follow)
    when = now or _now()
    if mode:
        follow.mode = _clean_mode(mode, Mode.SUGGEST)
    if formats:
        follow.formats = getting.clean_formats(formats)
    _record(session, acting, follow, "changed", when, mode=follow.mode, formats=follow.formats)
    return follow


def pause(session: Session, acting: Acting, follow_id: int, on: bool = True, *, now: datetime | None = None) -> Follow:
    follow = get(session, follow_id)
    _live(follow)
    follow.state = State.PAUSED.value if on else State.ACTIVE.value
    _record(session, acting, follow, "paused" if on else "resumed", now or _now())
    return follow


def unfollow(session: Session, acting: Acting, follow_id: int, *, now: datetime | None = None) -> Follow:
    """End a follow: nothing more is wanted for it. What it wanted stays wanted, and the record stays."""
    follow = get(session, follow_id)
    _live(follow)
    follow.state = State.ENDED.value
    _record(session, acting, follow, "ended", now or _now())
    return follow


# --- syncing -------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Synced:
    follow: Follow
    new: int = 0
    wanted: int = 0
    suggested: int = 0
    ok: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def say(self) -> str:
        return " ".join(self.notes)


def _listing(session: Session, acting: Acting, follow: Follow, when: datetime) -> list[Record]:
    if follow.target == Target.SERIES.value:
        return list(metadata.find_series(session, acting, follow.provider_key, refresh=True, now=when).records)
    return list(metadata.find_author_works(session, acting, follow.provider_key, refresh=True, now=when).records)


def _all_held(session: Session, follow: Follow) -> bool:
    """Every listed entry is held in every format the follow covers."""
    listed = [entry for entry in follow.entries if entry.state != EntryState.EXCLUDED.value]
    if not listed:
        return False
    for entry in listed:
        record = Record.from_json(entry.record)
        for kind in follow.formats:
            media = getting.find(session, kind, record, entry.work)
            if media is None or not media.copies:
                return False
    return True


def sync(session: Session, acting: Acting, follow_id: int, *, now: datetime | None = None) -> Synced:
    """Ask the provider again and deal with what is new. Never raises for an outage: the follow says it cannot sync."""
    follow = get(session, follow_id)
    _live(follow)
    when = now or _now()
    done = Synced(follow)
    try:
        records = _listing(session, acting, follow, when)
    except ProviderUnavailable as outage:
        follow.last_synced_at, follow.last_sync_ok = when, False
        follow.last_sync_note = f"Can't sync: {outage}"
        done.ok = False
        done.notes.append(follow.last_sync_note)
        return done
    follow.last_sync_ok = True
    session.flush()
    session.refresh(follow)
    known = {entry.work for entry in follow.entries}
    dismissed = {entry.identity for entry in follow.entries if entry.state == EntryState.DISMISSED.value}
    if follow.target == Target.AUTHOR.value:
        language = filters.language_code(str(settings.get(session, "household_language")))
        kept, left = filters.keep(records, follow.name, language)
    else:
        kept, left = [record for record in records if record.work], []
    fresh = [record for record in kept if f"openlibrary:{record.work}" not in known]
    for record, why in left:
        work = f"openlibrary:{record.work}"
        if work not in known:
            known.add(work)
            session.add(_entry(follow, record, Origin.NEW, EntryState.EXCLUDED, when, why))
    automatic = follow.mode == Mode.AUTOMATIC.value and follow.target == Target.SERIES.value
    if automatic and len(fresh) > AUTOMATIC_LIMIT:
        automatic = False
        done.notes.append(f"{len(fresh)} new entries is more than {AUTOMATIC_LIMIT}, so they are suggestions to look "
                          "at, not wants.")
    for record in fresh:
        done.new += 1
        identity = filters.identity(record)
        if identity in dismissed:
            session.add(_entry(follow, record, Origin.NEW, EntryState.DISMISSED, when, "dismissed before"))
        elif automatic:
            got = getting.get_work(session, acting, record, follow.formats)
            session.add(_entry(follow, record, Origin.NEW, EntryState.WANTED, when))
            done.wanted += sum(one.result in (getting.MADE, getting.WANTED) for one in got)
        else:
            session.add(_entry(follow, record, Origin.NEW, EntryState.SUGGESTED, when))
            done.suggested += 1
    follow.last_synced_at = when
    done.notes.insert(0, f"Checked: {done.new} new, {done.wanted} wanted, {done.suggested} to look at.")
    session.flush()
    session.refresh(follow)
    if follow.target == Target.SERIES.value and _all_held(session, follow):
        follow.state = State.FINISHED.value
        done.notes.append("Everything in the series is held, so the follow has ended.")
    follow.last_sync_note = " ".join(done.notes)
    _record(session, acting, follow, "synced", when, new=done.new, wanted=done.wanted, suggested=done.suggested)
    return done


def due(session: Session, now: datetime) -> list[Follow]:
    """Active follows whose sync is due, the longest waiting first."""
    session.flush()
    return list(session.scalars(select(Follow).where(Follow.state == State.ACTIVE.value).where(
        (Follow.last_synced_at.is_(None)) | (Follow.last_synced_at <= now - SYNC_EVERY)
        | (Follow.last_sync_ok.is_(False) & (Follow.last_synced_at <= now - RETRY_AFTER))
    ).order_by(func.coalesce(Follow.last_synced_at, Follow.created_at))))


def tick(session: Session, acting: Acting, *, now: datetime | None = None, limit: int = 1) -> int:
    """One round of the worker: sync the follow that has waited longest, if one is due. Returns how many."""
    when = now or _now()
    count = 0
    for follow in due(session, when)[:limit]:
        sync(session, acting, follow.id, now=when)
        count += 1
    return count


# --- suggestions ---------------------------------------------------------------------------------------------------


def _entry_of(session: Session, entry_id: int) -> FollowEntry:
    found = session.get(FollowEntry, entry_id)
    if found is None:
        raise Refusal("follow_entry_not_found", {"entry_id": entry_id})
    return found


def accept(session: Session, acting: Acting, entry_id: int, formats: Sequence[str] | None = None,
           *, now: datetime | None = None) -> list[getting.Got]:
    """Get a suggested entry (in the formats chosen, else the follow's) and mark it wanted. Refuses
    (``follow_entry_not_suggested``) when it is no longer a suggestion: another member may have answered it."""
    entry = _entry_of(session, entry_id)
    if entry.state != EntryState.SUGGESTED.value:
        raise Refusal("follow_entry_not_suggested", {"title": entry.title, "state": entry.state})
    follow = entry.follow
    got = getting.get_work(session, acting, Record.from_json(entry.record), formats or follow.formats)
    entry.state, entry.updated_at = EntryState.WANTED.value, now or _now()
    _record(session, acting, follow, "accepted a suggestion", entry.updated_at, entry=entry.id, title=entry.title)
    return got


def dismiss(session: Session, acting: Acting, entry_id: int, *, now: datetime | None = None) -> FollowEntry:
    entry = _entry_of(session, entry_id)
    if entry.state != EntryState.SUGGESTED.value:
        raise Refusal("follow_entry_not_suggested", {"title": entry.title, "state": entry.state})
    entry.state, entry.updated_at = EntryState.DISMISSED.value, now or _now()
    _record(session, acting, entry.follow, "dismissed a suggestion", entry.updated_at, entry=entry.id,
            title=entry.title)
    return entry


# --- backfill ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BackfillPart:
    kind: str
    to_get: list[FollowEntry]
    held: list[FollowEntry]
    wanted: list[FollowEntry]


def backfill_plan(session: Session, follow_id: int) -> list[BackfillPart]:
    """What a backfill would do for each format: the back catalogue not yet held or wanted, and what is skipped. It
    wants nothing."""
    follow = get(session, follow_id)
    _live(follow)
    parts = []
    for kind in follow.formats:
        part = BackfillPart(kind, [], [], [])
        for entry in entries(follow, EntryState.LISTED.value):
            if entry.origin != Origin.BACKLIST.value:
                continue
            media = getting.find(session, kind, Record.from_json(entry.record), entry.work)
            if media is not None and media.copies:
                part.held.append(entry)
            elif media is not None and media.wanted:
                part.wanted.append(entry)
            else:
                part.to_get.append(entry)
        parts.append(part)
    return parts


def backfill(session: Session, acting: Acting, follow_id: int, *, now: datetime | None = None
             ) -> list[tuple[str, int, int | None]]:
    """Want the back catalogue of a follow: one want list for each format, confirmed, wanted five a round. Returns
    ``(kind, entries, list id)`` for each format. Refuses (``follow_nothing_to_backfill``) when nothing is left."""
    when = now or _now()
    follow = get(session, follow_id)
    plan = backfill_plan(session, follow_id)
    if not any(part.to_get for part in plan):
        raise Refusal("follow_nothing_to_backfill", {"name": follow.name})
    made = []
    for part in plan:
        if not part.to_get:
            made.append((part.kind, 0, None))
            continue
        noun = "ebooks" if part.kind == search.BOOK else "audiobooks"
        want_list = wantlists.create_from_records(
            session, acting, part.kind, [Record.from_json(entry.record) for entry in part.to_get],
            f"{follow.name} backfill ({noun})", source="series", follow=follow.id)
        queue.confirm(session, acting, want_list.id, now=when)
        made.append((part.kind, len(part.to_get), want_list.id))
    for part in plan:
        for entry in part.to_get + part.held + part.wanted:
            entry.state, entry.updated_at = EntryState.WANTED.value, when
    _record(session, acting, follow, "backfilled", when, entries=sum(count for _, count, _ in made))
    return made


__all__ = ["AUTOMATIC_LIMIT", "BackfillPart", "RETRY_AFTER", "SYNC_EVERY", "Synced", "accept", "backfill",
           "backfill_plan", "candidates", "dismiss", "due", "entries", "follow_author", "follow_series", "get",
           "listing", "pause", "suggestion_count", "suggestions", "sync", "tick", "unfollow", "update"]
