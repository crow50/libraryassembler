"""One search box for the Add page: works grouped by series, one ISBN each, and a state for each format (#229).

**Groups.** A work that a provider says is in a series is shown under that series, the whole series in reading order
(the hits are completed from the provider's list of the series, at most ``MAX_SERIES`` of them). Works with no series
follow, one row for one title and first author. Boxed sets, omnibuses and "A, B, C" titles are kept apart as
**collections**: they are not one book and are never offered as one.

**One work, one ISBN.** A result is a work: it carries the provider's work id, and at most one ISBN, chosen by the
lowest ISBN-13 (the household's rule of #171 when nothing else is known). The other ISBNs stay in the cached record. A
result's audiobook carries none.

**A state for each format.** For ebook and audiobook each: not in the library, in the library but not wanted, wanted
(with where the search stands), or held. A media is found by an ISBN it holds (ebooks), or else the exact normalised
title and authors of that kind; a merged media never counts. A media made from the work (#230) is found first.

An ISBN or an ASIN typed in the box is looked up as such: an ISBN names one work (with its series), an ASIN one
audiobook.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..library import identifiers
from ..library.kinds import MediaKind
from ..library.models import Identifier, Media
from ..library.names import author_keys, key_of, main_title
from ..members.service import Acting
from ..metadata import service as metadata
from ..metadata.providers import ProviderUnavailable, Record
from ..refusal import Refusal
from ..retrieval import wanted

#: How many series one search lists whole.
MAX_SERIES = 3
#: What a result costs to look up in the library; a long answer is cut here (a provider returns about twenty).
MAX_RESULTS = 40

BOOK, AUDIOBOOK = MediaKind.BOOK.value, MediaKind.AUDIOBOOK.value

_COLLECTION = re.compile(
    r"(\b(box(ed)?\s?sets?|omnibus|collection|compendium|anthology of|bundle|series set|complete (series|saga|"
    r"works|trilogy|collection|set)|(books?|vol(ume)?s?\.?) \d+\s*(-|to|through|&|and)\s*\d+|"
    r"\d+[- ](book|volume) (set|series|collection))\b|^(the )?complete\b|\btrilogy\)?\s*$)", re.IGNORECASE)
_ASIN = re.compile(r"[0-9A-Z]{10}")


class Typed(StrEnum):
    """What the box held."""

    TEXT = "text"
    ISBN = "isbn"
    ASIN = "asin"


def classify(text: str) -> tuple[Typed, str]:
    """``(what, value)``: an ISBN (10 or 13, hyphens allowed, check digit right) or an ASIN (ten letters and digits with
    a letter in them, as Audible's start B0) typed alone is one, anything else is a search."""
    compact = re.sub(r"[\s-]", "", text).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]|97[89][0-9]{10}", compact):
        found = identifiers.isbn13(compact)
        if found:
            return Typed.ISBN, found
    if _ASIN.fullmatch(compact) and compact.startswith("B0") and re.search(r"[A-Z]", compact):
        return Typed.ASIN, compact
    return Typed.TEXT, " ".join(text.split())


def is_collection(title: str) -> bool:
    """A title that names several books (a boxed set, an omnibus, "Dune, Dune Messiah, Children of Dune")."""
    return bool(_COLLECTION.search(title)) or title.count(",") >= 2


def choose_isbn(record: Record) -> str | None:
    """The one ISBN a result carries: the lowest ISBN-13 the provider lists (the same answer every time)."""
    isbns = sorted(value for scheme, value in record.identifiers if scheme == "isbn")
    return isbns[0] if isbns else None


def row_id(work: str | None, asin: str | None) -> str:
    """The id of a result's row on the page, so a redirect can bring the person back to it."""
    return "w-" + (work or f"asin:{asin}").replace(":", "-")


@dataclass(frozen=True, slots=True)
class FormatState:
    """Where the library stands on one format of one work, in words for a page."""

    kind: str  # book or audiobook
    code: str  # absent, idle, held, searching, downloading, waiting, attention, ingesting
    label: str
    media_id: int | None = None
    detail: str | None = None

    @property
    def held(self) -> bool:
        return self.code == "held"

    @property
    def wanted(self) -> bool:
        return self.code in ("searching", "downloading", "waiting", "attention", "ingesting")


ABSENT = {BOOK: FormatState(BOOK, "absent", "not in the library"),
          AUDIOBOOK: FormatState(AUDIOBOOK, "absent", "not in the library")}


@dataclass(frozen=True, slots=True)
class Hit:
    """One work a provider listed."""

    record: Record
    #: ``openlibrary:OL27448W``, or ``None`` for a result with no provider work id (an Audnexus audiobook).
    work: str | None
    isbn: str | None
    asin: str | None
    #: The formats this result can be got in: both for a work, only the audiobook for an ASIN.
    formats: tuple[str, ...]
    ebook: FormatState
    audiobook: FormatState

    @property
    def title(self) -> str:
        return self.record.title

    @property
    def authors(self) -> list[str]:
        return self.record.authors

    @property
    def year(self) -> int | None:
        return self.record.year

    @property
    def position(self) -> float | None:
        return self.record.series_position

    def state(self, kind: str) -> FormatState:
        return self.ebook if kind == BOOK else self.audiobook

    @property
    def row_id(self) -> str:
        return row_id(self.work, self.asin)

    @property
    def open_formats(self) -> tuple[str, ...]:
        """The formats that can still be got: not held, not wanted (an unwanted media in the library can be wanted)."""
        return tuple(kind for kind in self.formats if self.state(kind).code in ("absent", "idle"))


@dataclass(frozen=True, slots=True)
class Group:
    """A series with the works of it a provider lists, in reading order."""

    key: str
    name: str
    authors: list[str]
    hits: list[Hit]
    #: The works the search itself found (as opposed to the ones added from the series list), by work id.
    found: frozenset[str]
    #: False when the provider's list of the whole series could not be had: the group holds only what matched.
    whole: bool = True

    def count(self, kind: str) -> tuple[int, int]:
        """``(held, wanted)`` of this format among the group's works."""
        states = [hit.state(kind) for hit in self.hits]
        return sum(state.held for state in states), sum(state.wanted for state in states)


@dataclass(frozen=True, slots=True)
class Found:
    query: str
    typed: Typed
    groups: list[Group] = field(default_factory=list)
    works: list[Hit] = field(default_factory=list)
    collections: list[Hit] = field(default_factory=list)
    from_cache: bool = True
    #: Things a person should be told: a series that could not be listed whole, series data a provider does not give.
    notes: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.groups or self.works or self.collections)


# --- the state of each format --------------------------------------------------------------------------------------


def _state(session: Session, kind: str, media: Media | None) -> FormatState:
    if media is None:
        return ABSENT[kind]
    said = wanted.state_of(session, media)
    return FormatState(kind, said.code, said.label, media.id, said.detail)


def library_media(session: Session, kind: str, record: Record, isbns: Sequence[str]) -> Media | None:
    """The media of this kind a result is: the one made from its work, else one that holds one of its ISBNs (ebooks
    only: an audiobook never carries an ebook's ISBN), else the one exact normalised title and authors."""
    if record.work:
        found = session.scalar(select(Media).where(Media.work == f"openlibrary:{record.work}", Media.kind == kind,
                                                   Media.merged_into_id.is_(None)).order_by(Media.id))
        if found is not None:
            return found
    if kind == BOOK and isbns:
        found = session.scalar(select(Media).join(Identifier).where(
            Identifier.scheme == "isbn", Identifier.value.in_(list(isbns)), Media.kind == BOOK,
            Media.merged_into_id.is_(None)).order_by(Media.id))
        if found is not None:
            return found
    if kind == AUDIOBOOK:
        asin = record.asin
        if asin:
            found = session.scalar(select(Media).join(Identifier).where(
                Identifier.scheme == "asin", Identifier.value == asin, Media.kind == AUDIOBOOK,
                Media.merged_into_id.is_(None)))
            if found is not None:
                return found
    wanted_authors = author_keys(record.authors)
    if not wanted_authors:
        return None
    for candidate in session.scalars(select(Media).where(
            Media.kind == kind, Media.title_key == key_of(record.title), Media.merged_into_id.is_(None))
            .order_by(Media.id)):
        if author_keys(candidate.author_names) == wanted_authors:
            return candidate
    return None


def _hit(session: Session, record: Record) -> Hit:
    isbns = [value for scheme, value in record.identifiers if scheme == "isbn"]
    work = f"openlibrary:{record.work}" if record.work else None
    asin = record.asin
    formats = (AUDIOBOOK,) if asin and not work else (BOOK, AUDIOBOOK)
    ebook = _state(session, BOOK, library_media(session, BOOK, record, isbns)) if BOOK in formats else ABSENT[BOOK]
    audio = _state(session, AUDIOBOOK, library_media(session, AUDIOBOOK, record, []))
    return Hit(record=record, work=work, isbn=choose_isbn(record), asin=asin, formats=formats,
               ebook=ebook, audiobook=audio)


# --- grouping ------------------------------------------------------------------------------------------------------


def _identity(record: Record) -> tuple[str, frozenset[str]]:
    return key_of(main_title(record.title)), author_keys(record.authors)


def _same_book(a: tuple[str, frozenset[str]], b: tuple[str, frozenset[str]]) -> bool:
    """The same main title, and the same authors or one side naming none (Open Library has untagged duplicates)."""
    return a[0] == b[0] and (not a[1] or not b[1] or bool(a[1] & b[1]))


def _ordered(records: Sequence[Record]) -> list[Record]:
    return sorted(records, key=lambda record: (record.series_position is None, record.series_position or 0.0,
                                               record.title.casefold()))


def _whole_series(session: Session, acting: Acting, key: str, hits: list[Record], now: datetime | None,
                  refresh: bool) -> tuple[list[Record], bool]:
    """The works of a series: the provider's whole list, with any hit it lacks added; or the hits alone, and False."""
    try:
        listed = metadata.find_series(session, acting, key, refresh=refresh, now=now).records
    except ProviderUnavailable:
        return _ordered(hits), False
    listed = [record for record in listed if record.series_key == key]
    if not listed:
        return _ordered(hits), True
    have = {record.work for record in listed if record.work}
    extra = [record for record in hits if record.work not in have]
    return _ordered(listed + extra), True


def _dedupe(records: Sequence[Record]) -> list[Record]:
    """One record for one book: of two with the same main title and author, the one with the more editions, in the
    place of the first."""
    kept: list[Record] = []
    for record in records:
        for index, other in enumerate(kept):
            if _same_book(_identity(record), _identity(other)) and (
                    record.series_position == other.series_position or None in (record.series_position,
                                                                                other.series_position)):
                if (record.edition_count or 0) > (other.edition_count or 0):
                    kept[index] = record
                break
        else:
            kept.append(record)
    return kept


def series_group(session: Session, acting: Acting, key: str, *, refresh: bool = False,
                 now: datetime | None = None) -> Group | None:
    """The whole of one series as a group, or ``None`` when no provider lists it. Raises ``ProviderUnavailable``."""
    key = key.strip().upper()
    listed = [record for record in metadata.find_series(session, acting, key, refresh=refresh, now=now).records
              if record.series_key == key]
    if not listed:
        return None
    whole = _dedupe(_ordered(listed))
    authors = max((record.authors for record in whole if record.authors),
                  key=lambda names: sum(names == other.authors for other in whole), default=[])
    return Group(key=key, name=whole[0].series or "", authors=list(authors),
                 hits=[_hit(session, record) for record in whole], found=frozenset())


_FILLER = frozenset({"a", "an", "the", "of", "and", "by", "in", "to", "on"})


def relevant(records: Sequence[Record], text: str) -> list[Record]:
    """The results that carry one of the typed words in their title, series or authors. Open Library's text search
    pads its answer with books that only mention a word somewhere ("Peril at End House" for "dune"); those are left out.
    If that would leave nothing (a misspelling, a word in another language), the results are returned as they are."""
    typed = {word for word in key_of(text).split() if word not in _FILLER} or set(key_of(text).split())
    kept = [record for record in records
            if typed & set(key_of(" ".join([record.title, record.series or "", *record.authors])).split())]
    return kept or list(records)


def search(session: Session, acting: Acting, text: str, *, refresh: bool = False,
           now: datetime | None = None) -> Found:
    """Answer the box. Refuses (``lookup_empty``, ``identifier_invalid``, ``metadata_providers_off``) and raises
    ``ProviderUnavailable`` when no provider answered; a series that could not be listed whole is a note, not a
    failure."""
    typed, value = classify(text or "")
    if not value:
        raise Refusal("lookup_empty")
    if typed is Typed.ISBN:
        found = metadata.find(session, acting, isbn=value, refresh=refresh, now=now)
    elif typed is Typed.ASIN:
        found = metadata.find(session, acting, asin=value, refresh=refresh, now=now)
    else:
        found = metadata.find_works(session, acting, value, refresh=refresh, now=now)
    # A work with no author can never be matched to a release (the name rule checks an author's surname): leave it out.
    records = [record for record in found.records if record.title.strip() and (record.authors or record.asin)]
    if typed is Typed.TEXT:
        records = relevant(records, value)
    notes: list[str] = []
    singles: list[Record] = []
    collections: list[Record] = []
    by_series: dict[str, list[Record]] = {}
    for record in records[:MAX_RESULTS]:
        if is_collection(record.title):
            collections.append(record)
        elif record.series_key and (record.series_key in by_series or len(by_series) < MAX_SERIES):
            by_series.setdefault(record.series_key, []).append(record)
        else:
            singles.append(record)
    groups: list[Group] = []
    for key, hits in by_series.items():
        whole, listed = _whole_series(session, acting, key, hits, now, refresh)
        whole = _dedupe(whole)
        if not listed:
            notes.append(f"The series “{hits[0].series}” could not be listed whole just now; these are the books "
                         "that matched.")
        authors = max((record.authors for record in whole if record.authors),
                      key=lambda names: sum(names == other.authors for other in whole), default=[])
        groups.append(Group(key=key, name=hits[0].series or "", authors=list(authors),
                            hits=[_hit(session, record) for record in whole],
                            found=frozenset(f"openlibrary:{record.work}" for record in hits if record.work),
                            whole=listed))
    in_groups = [_identity(hit.record) for group in groups for hit in group.hits]
    loose = [record for record in _dedupe(singles) if not any(_same_book(_identity(record), seen)
                                                              for seen in in_groups)]
    if records and not any(record.series_key for record in records) and typed is Typed.TEXT:
        if not any(getattr(provider, "series_works", None) for provider in metadata.enabled(session)):
            notes.append("No metadata provider that lists series is switched on, so the results are not grouped.")
    return Found(query=value, typed=typed, groups=groups, works=[_hit(session, record) for record in loose],
                 collections=[_hit(session, record) for record in collections], from_cache=found.from_cache,
                 notes=notes)


__all__ = ["ABSENT", "AUDIOBOOK", "BOOK", "FormatState", "Found", "Group", "Hit", "MAX_SERIES", "Typed",
           "choose_isbn", "series_group", "classify", "is_collection", "main_title", "row_id", "search"]
