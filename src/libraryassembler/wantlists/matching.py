"""Matching a want list's entries into buckets, on strong evidence only (spec 4.7, #216).

**Strong evidence** is a provider identifier (an ISBN or ASIN a media already has, or that a provider answers for) or
**one** exact normalized title and author of the right kind. A near match is a suggestion, never a match. Nothing is
wanted by matching: it only says what each entry is.

For each entry, in list order:

1. The library first. A media the entry's identifier names, or whose title and authors are exactly the entry's, is the
   entry: **held** (never re-wanted), **wanted** already, or **matched** (an existing media that is not wanted yet).
2. Otherwise a provider is asked, paced by the worker (a few entries a round): an ISBN of Open Library (books), an
   ASIN of Audnexus (audiobooks), a title and author of the providers' search (books). One strong answer is **matched**
   (and its record kept as the candidate), several are **ambiguous** (the candidates are kept), none is **unmatched**
   (the near ones kept as suggestions).
3. What cannot be checked is **unverifiable**, with the reason: an audiobook given only by title (spec 4.7: that needs
   Hardcover, so paste an ASIN or use Add anyway), an ISBN on an audiobook list (it would attach to the ebook), an ASIN
   on a book list, or every provider off or down. Entries whose providers were down are tried again by later rounds.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import media as media_service
from ..library.models import AUTHOR_SEPARATOR, Media
from ..library.names import author_keys, key_of
from ..members.service import Acting
from ..metadata import service as metadata
from ..metadata.providers import ProviderUnavailable, Record
from ..refusal import Refusal
from .models import Bucket, EntryState, ListState, WantList, WantListEntry

#: How many entries one round of the worker matches (the providers are asked about one a second).
PER_TICK = 5
#: How many candidates an ambiguous entry keeps, and how many near matches an unmatched one keeps as suggestions.
MAX_CANDIDATES = 5
MAX_SUGGESTIONS = 3
DOWN = "want_entry_providers_down"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _names(entry: WantListEntry) -> list[str]:
    return [name for name in entry.authors.split(AUTHOR_SEPARATOR) if name]


def _put(entry: WantListEntry, bucket: Bucket, now: datetime, *, state: EntryState | None = None,
         candidates: list[Record] | None = None, media: Media | None = None, code: str | None = None,
         details: dict | None = None) -> None:
    entry.bucket = bucket.value
    entry.candidates = [record.to_json() for record in candidates or []]
    entry.media_id = media.id if media is not None else None
    entry.reason_code = code
    entry.reason_details = reasons.record(code, reasons.Outcome.MEDIA, details) if code else None
    if state is not None:
        entry.state = state.value
    elif bucket in (Bucket.HELD, Bucket.WANTED):
        entry.state = EntryState.DONE.value
    entry.updated_at = now


def _library_bucket(entry: WantListEntry, media: Media, now: datetime) -> None:
    """An entry that is a media the library has: held and wanted ones are done, others are matched."""
    bucket = Bucket.HELD if media.copies else Bucket.WANTED if media.wanted else Bucket.MATCHED
    _put(entry, bucket, now, media=media)


def _in_library(session: Session, entry: WantListEntry, kind: str, identifiers: list[tuple[str, str]]
                ) -> tuple[Media | None, bool]:
    """``(media, several)``: the media of this kind an identifier names, else the one exact title and authors; and
    whether more than one media is exactly that title and authors."""
    for scheme, value in identifiers:
        found = media_service.find_by_identifier(session, scheme, value)
        if found is not None and found.kind == kind and found.merged_into_id is None:
            return found, False
    names = _names(entry)
    if not entry.title or not names:
        return None, False
    wanted = author_keys(names)
    same = [item for item in session.scalars(select(Media).where(
        Media.kind == kind, Media.title_key == key_of(entry.title), Media.merged_into_id.is_(None)).order_by(Media.id))
        if author_keys(item.author_names) == wanted]
    return (same[0] if same else None), len(same) > 1


def _strong(entry: WantListEntry, records: list[Record]) -> tuple[list[Record], list[Record]]:
    """The records that are exactly this title and carry every author the entry names, one of each; and the rest."""
    wanted_title, wanted_authors = key_of(entry.title or ""), author_keys(_names(entry))
    strong: dict[tuple, Record] = {}
    near: list[Record] = []
    for record in records:
        identity = (key_of(record.title), author_keys(record.authors))
        if wanted_authors and key_of(record.title) == wanted_title and wanted_authors <= identity[1]:
            strong.setdefault(identity, record)
        else:
            near.append(record)
    return list(strong.values()), near


def _lookup(session: Session, acting: Acting, now: datetime, **ask: str) -> list[Record] | None:
    """What the providers say; ``None`` when none could answer (off, down, or none takes this kind of question)."""
    wanted = "isbn" if ask.get("isbn") else "asin" if ask.get("asin") else "search"
    if not any(wanted in metadata.takes(provider) for provider in metadata.enabled(session)):
        return None
    try:
        return metadata.find(session, acting, now=now, **ask).records
    except ProviderUnavailable:
        return None
    except Refusal as refusal:
        if refusal.code == "metadata_providers_off":
            return None
        raise


def _by_record(session: Session, entry: WantListEntry, kind: str, record: Record, now: datetime) -> bool:
    """If the library already has the media a provider's record names, the entry is that media."""
    media, _ = _in_library(session, entry, kind, list(record.identifiers))
    if media is None:
        return False
    _library_bucket(entry, media, now)
    return True


def match_entry(session: Session, acting: Acting, entry: WantListEntry, *, now: datetime | None = None) -> Bucket:
    """Put one entry in its bucket. An entry that is not open and pending (or retryable) is left alone."""
    when = now or _now()
    kind = entry.want_list.kind
    pairs = ([("isbn", entry.isbn)] if entry.isbn else []) + ([("asin", entry.asin)] if entry.asin else [])
    media, several = _in_library(session, entry, kind, pairs)
    if several:
        _put(entry, Bucket.AMBIGUOUS, when, code="want_entry_library_several", details={"title": entry.title or ""})
        return Bucket.AMBIGUOUS
    if media is not None:
        _library_bucket(entry, media, when)
        return Bucket(entry.bucket)

    # Identifiers the library does not have: ask a provider that can answer for this kind.
    if entry.isbn or entry.asin:
        if kind == "audiobook" and not entry.asin:
            _put(entry, Bucket.UNVERIFIABLE, when, code="want_entry_isbn_on_audiobook")
            return Bucket.UNVERIFIABLE
        if kind == "book" and not entry.isbn and not entry.title:
            _put(entry, Bucket.UNVERIFIABLE, when, code="want_entry_asin_on_book")
            return Bucket.UNVERIFIABLE
        if (kind == "audiobook" and entry.asin) or (kind == "book" and entry.isbn):
            ask = {"asin": entry.asin} if kind == "audiobook" else {"isbn": entry.isbn}
            records = _lookup(session, acting, when, **ask)
            if records is None:
                _put(entry, Bucket.UNVERIFIABLE, when, code=DOWN)
                return Bucket.UNVERIFIABLE
            if records:
                if not _by_record(session, entry, kind, records[0], when):
                    _put(entry, Bucket.MATCHED, when, candidates=records[:1])
                return Bucket(entry.bucket)
            if not entry.title:
                _put(entry, Bucket.UNMATCHED, when)
                return Bucket.UNMATCHED

    # A title and authors.
    if kind == "audiobook":
        _put(entry, Bucket.UNVERIFIABLE, when, code="want_entry_audiobook_needs_asin")
        return Bucket.UNVERIFIABLE
    authors = entry.authors.replace(AUTHOR_SEPARATOR, ", ")
    records = _lookup(session, acting, when, title=entry.title or "", authors=authors)
    if records is None:
        _put(entry, Bucket.UNVERIFIABLE, when, code=DOWN)
        return Bucket.UNVERIFIABLE
    strong, near = _strong(entry, records)
    if len(strong) == 1:
        if not _by_record(session, entry, kind, strong[0], when):
            _put(entry, Bucket.MATCHED, when, candidates=strong)
    elif strong:
        _put(entry, Bucket.AMBIGUOUS, when, candidates=strong[:MAX_CANDIDATES])
    else:
        _put(entry, Bucket.UNMATCHED, when, candidates=near[:MAX_SUGGESTIONS])
    return Bucket(entry.bucket)


def _waiting(session: Session, limit: int) -> list[WantListEntry]:
    """Entries to match, in list order: pending ones, and ones whose providers were down."""
    session.flush()  # sessions here do not autoflush, and an entry just sent to be matched again must be seen
    return list(session.scalars(
        select(WantListEntry).join(WantList, WantList.id == WantListEntry.list_id)
        .where(WantList.state.in_([ListState.MATCHING.value, ListState.CONFIRMED.value]),
               WantListEntry.state == EntryState.OPEN.value,
               (WantListEntry.bucket == Bucket.PENDING.value)
               | ((WantListEntry.bucket == Bucket.UNVERIFIABLE.value) & (WantListEntry.reason_code == DOWN)))
        .order_by(WantList.id, WantListEntry.position).limit(limit)))


def settle(session: Session, want_list: WantList, now: datetime | None = None) -> None:
    """A list whose every entry has been looked at is ready for a person (review)."""
    session.flush()
    pending = session.scalar(select(WantListEntry.id).where(
        WantListEntry.list_id == want_list.id, WantListEntry.bucket == Bucket.PENDING.value).limit(1))
    if pending is None and want_list.state == ListState.MATCHING.value:
        want_list.state, want_list.updated_at = ListState.REVIEW.value, now or _now()


def tick(session: Session, acting: Acting, *, now: datetime | None = None, limit: int = PER_TICK) -> int:
    """One round of matching: the next few entries in list order. Returns how many were looked at."""
    when = now or _now()
    done = 0
    touched: dict[int, WantList] = {}
    for entry in _waiting(session, limit):
        match_entry(session, acting, entry, now=when)
        touched[entry.list_id] = entry.want_list
        done += 1
    for want_list in touched.values():
        settle(session, want_list, when)
    return done


__all__ = ["DOWN", "MAX_CANDIDATES", "MAX_SUGGESTIONS", "PER_TICK", "match_entry", "settle", "tick"]
