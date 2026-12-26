"""Confirming a want list, the paced queue that wants it, and resolving what is left (spec 4.7, #217).

**Nothing is wanted before a confirmation.** One confirmation (``confirm``) takes the entries that are Matched at that
moment and puts them in a paced queue in list order; each worker round (``tick``) makes the media (or finds the one the
entry names) and marks it wanted, a few at a time, so a long list does not flood the search. An entry that became
held or wanted meanwhile is not wanted again. What was queued is credited to the member who confirmed it.

The rest is resolved one entry at a time, each action checking the entry's **current** state first and refused with a
reason when it changed (``want_entry_not_open``): ``choose`` one of an ambiguous or unmatched entry's candidates (it
becomes Matched and joins the next confirmation), ``add_anyway`` (always works: an unverified media is made and wanted
now), ``rematch`` with corrected text, ``discard``. A list is **done** when no entry is open or queued, and can be
discarded whole. Everything is in the database, so a restart half way loses nothing.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..library import fields
from ..library import media as media_service
from ..library.models import AUTHOR_SEPARATOR, Media
from ..members.roles import Role
from ..members.service import Acting
from ..metadata.providers import Record
from ..provenance import recording
from ..provenance.recording import Actor, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import matching, parse, service
from .models import Bucket, EntryState, ListState, WantList, WantListEntry

#: How many queued entries one worker round wants.
PER_TICK = 5
#: What can still be done to an entry that is open: the buckets a person resolves.
RESOLVABLE = (Bucket.AMBIGUOUS.value, Bucket.UNMATCHED.value, Bucket.UNVERIFIABLE.value, Bucket.UNPARSEABLE.value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _record(session: Session, acting: Acting, want_list: WantList, step: str, now: datetime, **facts) -> None:
    recording.record(session, ActivityKind.WANTLIST, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=now,
                     generated=[NewEntity(EntityKind.WANTLIST, subject_id=str(want_list.id),
                                          attributes={"step": step, "state": want_list.state, **facts})])


def _entry(session: Session, list_id: int, entry_id: int) -> WantListEntry:
    found = session.get(WantListEntry, entry_id)
    if found is None or found.list_id != list_id:
        raise Refusal("want_entry_not_found", {"entry_id": entry_id})
    return found


def _open_list(session: Session, list_id: int) -> WantList:
    want_list = service.get(session, list_id)
    if want_list.state in (ListState.DONE.value, ListState.DISCARDED.value):
        raise Refusal("wantlist_closed", {"name": want_list.name, "state": want_list.state})
    return want_list


def _resolvable(entry: WantListEntry) -> None:
    """Refuse unless the entry is still open and in a bucket a person resolves."""
    if entry.state != EntryState.OPEN.value or entry.bucket not in RESOLVABLE:
        raise Refusal("want_entry_not_open", {"what": f"{entry.bucket} and {entry.state}"})


def refresh(session: Session, want_list: WantList, now: datetime | None = None) -> None:
    """A list with nothing open or queued is done; one that was done and has something open again is not."""
    session.flush()
    if want_list.state == ListState.DISCARDED.value:
        return
    waiting = service.open_count(session, want_list.id)
    when = now or _now()
    if waiting == 0 and want_list.state in (ListState.REVIEW.value, ListState.CONFIRMED.value):
        want_list.state, want_list.updated_at = ListState.DONE.value, when


# --- confirming -------------------------------------------------------------------------------------------------------


def confirm(session: Session, acting: Acting, list_id: int, *, now: datetime | None = None) -> int:
    """Queue every entry that is Matched. Returns how many. Refuses while entries are still being matched
    (``wantlist_still_matching``) or when none is matched (``wantlist_nothing_matched``)."""
    when = now or _now()
    want_list = _open_list(session, list_id)
    session.flush()
    pending = session.scalar(select(func.count(WantListEntry.id)).where(
        WantListEntry.list_id == list_id, WantListEntry.bucket == Bucket.PENDING.value)) or 0
    if pending:
        raise Refusal("wantlist_still_matching", {"count": pending})
    matched = list(session.scalars(select(WantListEntry).where(
        WantListEntry.list_id == list_id, WantListEntry.bucket == Bucket.MATCHED.value,
        WantListEntry.state == EntryState.OPEN.value).order_by(WantListEntry.position)))
    if not matched:
        raise Refusal("wantlist_nothing_matched", {"name": want_list.name})
    for entry in matched:
        entry.state, entry.updated_at = EntryState.QUEUED.value, when
    who = acting.actor.responsible
    want_list.state, want_list.confirmed_at, want_list.updated_at = ListState.CONFIRMED.value, when, when
    want_list.confirmed_by, want_list.confirmed_by_id = who.name, acting.member_id
    _record(session, acting, want_list, "confirmed", when, queued=len(matched))
    return len(matched)


# --- the queue -----------------------------------------------------------------------------------------------


def _credit(want_list: WantList, fallback: Acting) -> Acting:
    """The member who confirmed the list, for what the queue does on their behalf."""
    if want_list.confirmed_by_id is None:
        return fallback
    return Acting(Actor.member(want_list.confirmed_by_id, want_list.confirmed_by or "member"), Role.MEMBER,
                  fallback.through, want_list.confirmed_by_id)


def _make(session: Session, acting: Acting, kind: str, record: Record) -> tuple[Media, bool]:
    """The media a provider's record is, and whether it was just made (wanted). If the library already has one of the
    record's identifiers, that one."""
    pairs = list(record.identifiers)
    for scheme, value in pairs:
        found = media_service.find_by_identifier(session, scheme, value)
        if found is not None and found.kind == kind:
            return found, False
    free = [(scheme, value) for scheme, value in pairs if not media_service.find_by_identifier(session, scheme, value)]
    made = media_service.create_media(session, acting, kind=kind, title=record.title, authors=record.authors,
                                      description=record.description, identifier_pairs=free, wanted=True)
    return made, True


def _want(session: Session, acting: Acting, entry: WantListEntry, when: datetime) -> None:
    """Make the queued entry wanted. Held and already-wanted media are left alone and the entry says so."""
    kind = entry.want_list.kind
    media = session.get(Media, entry.media_id) if entry.media_id else None
    created = False
    if media is None:
        media, created = _make(session, acting, kind, Record.from_json(entry.candidates[0]))
    if media.merged_into_id is not None:
        media = session.get(Media, media.merged_into_id)
    if media.copies:
        entry.bucket = Bucket.HELD.value
    elif media.wanted and not created:
        entry.bucket = Bucket.WANTED.value
    elif not media.wanted:
        fields.edit(session, acting, media.id, {"wanted": True})
    entry.media_id, entry.state, entry.updated_at = media.id, EntryState.DONE.value, when


def tick(session: Session, fallback: Acting, *, now: datetime | None = None, limit: int = PER_TICK) -> int:
    """One round of the queue: the next few queued entries, in list order, are made wanted. Returns how many."""
    when = now or _now()
    session.flush()
    queued = list(session.scalars(
        select(WantListEntry).where(WantListEntry.state == EntryState.QUEUED.value)
        .order_by(WantListEntry.list_id, WantListEntry.position).limit(limit)))
    touched: dict[int, WantList] = {}
    for entry in queued:
        want_list = entry.want_list
        _want(session, _credit(want_list, fallback), entry, when)
        touched[want_list.id] = want_list
    for want_list in touched.values():
        refresh(session, want_list, when)
        if want_list.state == ListState.DONE.value:
            _record(session, _credit(want_list, fallback), want_list, "done", when)
    return len(queued)


# --- resolving one entry -------------------------------------------------------------------------------------


def choose(session: Session, acting: Acting, list_id: int, entry_id: int, index: int, *,
           now: datetime | None = None) -> WantListEntry:
    """Take one of an entry's candidates as the book it means. It becomes Matched (or held or wanted, if the library
    has it) and joins the next confirmation."""
    when = now or _now()
    want_list = _open_list(session, list_id)
    entry = _entry(session, list_id, entry_id)
    if entry.state != EntryState.OPEN.value or entry.bucket not in (Bucket.AMBIGUOUS.value, Bucket.UNMATCHED.value):
        raise Refusal("want_entry_not_open", {"what": f"{entry.bucket} and {entry.state}"})
    if not 0 <= index < len(entry.candidates):
        raise Refusal("want_entry_no_candidate", {"number": index + 1, "count": len(entry.candidates)})
    chosen = Record.from_json(entry.candidates[index])
    if not matching._by_record(session, entry, want_list.kind, chosen, when):
        matching._put(entry, Bucket.MATCHED, when, candidates=[chosen])
    _record(session, acting, want_list, "chose", when, entry=entry.id)
    return entry


def add_anyway(session: Session, acting: Acting, list_id: int, entry_id: int, *, now: datetime | None = None
               ) -> WantListEntry:
    """Make an unverified media from what the entry says and want it now. It always works (unless an identifier it
    names belongs to another media, ``identifier_held``). A later lookup can enrich it."""
    when = now or _now()
    want_list = _open_list(session, list_id)
    entry = _entry(session, list_id, entry_id)
    _resolvable(entry)
    if entry.bucket == Bucket.UNPARSEABLE.value and not (entry.isbn or entry.asin or entry.title):
        raise Refusal("want_entry_nothing_to_add", {"line": entry.raw[:80]})
    title = entry.title or (f"ISBN {entry.isbn}" if entry.isbn else f"ASIN {entry.asin}")
    pairs = media_service.identifier_pairs(isbn=entry.isbn, asin=entry.asin)
    kind = want_list.kind
    made = media_service.create_media(session, acting, kind=kind, title=title, authors=entry.authors,
                                      identifier_pairs=pairs, wanted=True)
    entry.media_id, entry.state, entry.updated_at = made.id, EntryState.DONE.value, when
    entry.reason_code, entry.reason_details = None, None
    _record(session, acting, want_list, "added anyway", when, entry=entry.id, media=made.id)
    refresh(session, want_list, when)
    return entry


def discard(session: Session, acting: Acting, list_id: int, entry_id: int, *, now: datetime | None = None
            ) -> WantListEntry:
    """Leave an entry out. An entry that is open or still queued may be; one already wanted may not."""
    when = now or _now()
    want_list = _open_list(session, list_id)
    entry = _entry(session, list_id, entry_id)
    if entry.state not in (EntryState.OPEN.value, EntryState.QUEUED.value):
        raise Refusal("want_entry_not_open", {"what": f"{entry.bucket} and {entry.state}"})
    entry.state, entry.updated_at = EntryState.DISCARDED.value, when
    _record(session, acting, want_list, "discarded an entry", when, entry=entry.id)
    refresh(session, want_list, when)
    return entry


def rematch(session: Session, acting: Acting, list_id: int, entry_id: int, *, text: str | None = None,
            now: datetime | None = None) -> WantListEntry:
    """Read the entry again from corrected text (one line, as pasted) and match it again. An entry the library could
    not read, find or check may be tried again; one in any other state is refused."""
    when = now or _now()
    want_list = _open_list(session, list_id)
    entry = _entry(session, list_id, entry_id)
    _resolvable(entry)
    parsed = parse.parse_line(text if text is not None else entry.raw)
    entry.raw = (text if text is not None else entry.raw)[:2000]
    entry.title, entry.authors = parsed.title, AUTHOR_SEPARATOR.join(parsed.authors)
    entry.isbn, entry.asin = parsed.isbn, parsed.asin
    entry.alternative = ({"title": parsed.alternative[0], "authors": list(parsed.alternative[1])}
                         if parsed.alternative else None)
    if parsed.problem:
        matching._put(entry, Bucket.UNPARSEABLE, when, code="want_entry_unreadable",
                      details={"problem": parsed.problem})
        return entry
    matching._put(entry, Bucket.PENDING, when)
    if want_list.state == ListState.REVIEW.value:
        want_list.state, want_list.updated_at = ListState.MATCHING.value, when
    return entry


def discard_list(session: Session, acting: Acting, list_id: int, *, now: datetime | None = None) -> WantList:
    """Throw a whole list away: every entry not yet wanted is left out. What was wanted stays wanted."""
    when = now or _now()
    want_list = _open_list(session, list_id)
    for entry in session.scalars(select(WantListEntry).where(
            WantListEntry.list_id == list_id,
            WantListEntry.state.in_([EntryState.OPEN.value, EntryState.QUEUED.value]))):
        entry.state, entry.updated_at = EntryState.DISCARDED.value, when
    want_list.state, want_list.updated_at = ListState.DISCARDED.value, when
    _record(session, acting, want_list, "discarded", when)
    return want_list


__all__ = ["PER_TICK", "RESOLVABLE", "add_anyway", "choose", "confirm", "discard", "discard_list", "refresh",
           "rematch", "tick"]
