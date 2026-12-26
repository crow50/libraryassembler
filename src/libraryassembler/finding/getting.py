"""Getting a work: as an ebook, an audiobook or both, each its own media on the same work (#230).

A pick on the Add page is one **work** (a provider's id for it, with its title, authors and series). For each format
asked, the media is found or made and marked wanted, and the worker searches for it in its next round:

* **Found** by the work and the kind, else by an ISBN it holds (ebooks) or an ASIN (audiobooks), else the one exact
  normalised title and authors of that kind. A media that is held is never re-wanted; one already wanted says so.
* **Made** with the work, the title and authors, **one** ISBN for an ebook and none for an audiobook (an audiobook's
  ISBN would be its ebook's: an ebook arrival would then match the audiobook). An ISBN another media already holds is
  left off, not refused: the pick is still a pick.
* **Linked to its series** at its place, by the series linking rule, when it is in none yet. A series the household set
  is never moved by a pick.

An ebook and an audiobook of one work are two media with the same ``work``; see ``siblings``.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..library import fields, merge, series as series_service
from ..library import media as media_service
from ..library.kinds import MediaKind
from ..library.models import Media
from ..members.service import Acting
from ..metadata.providers import Record
from ..refusal import Refusal
from . import search

#: What happened to one format.
MADE, WANTED, ALREADY, HELD = "made", "wanted", "already wanted", "held"
#: The words for a page.
SAID = {MADE: "added and wanted: the library will look for it", WANTED: "wanted: the library will look for it",
        ALREADY: "already wanted", HELD: "already in the library"}


@dataclass(frozen=True, slots=True)
class Got:
    """The result for one format of a work."""

    kind: str
    media: Media
    result: str
    notes: list[str] = field(default_factory=list)

    @property
    def said(self) -> str:
        return SAID[self.result]


def clean_formats(formats: Iterable[str] | None) -> list[str]:
    """The formats asked for, each once, ebook first. Refuses (``media_kind_invalid``) when none or an unknown one."""
    asked = list(formats or [])
    if not asked:
        raise Refusal("media_kind_invalid", {"kind": "(nothing chosen)"})
    kinds = {media_service.clean_kind(one).value for one in asked}
    return [kind.value for kind in MediaKind if kind.value in kinds]


def find(session: Session, kind: str, record: Record, work: str | None) -> Media | None:
    """The media of this kind a work is: by its work, an identifier it holds, or exact title and authors."""
    if work:
        found = session.scalar(select(Media).where(Media.work == work, Media.kind == kind,
                                                   Media.merged_into_id.is_(None)).order_by(Media.id))
        if found is not None:
            return found
    isbns = [value for scheme, value in record.identifiers if scheme == "isbn"]
    return search.library_media(session, kind, record, isbns if kind == search.BOOK else [])


def siblings(session: Session, media: Media) -> list[Media]:
    """The other media made from the same work (an ebook's audiobook and the other way round)."""
    if not media.work:
        return []
    return list(session.scalars(select(Media).where(
        Media.work == media.work, Media.id != media.id, Media.merged_into_id.is_(None)).order_by(Media.kind, Media.id)))


def _link_series(session: Session, acting: Acting, media: Media, record: Record) -> list[str]:
    """Put a media with no series in the work's, at its place. A failure is a note: the pick still stands."""
    if not record.series or media.series_memberships:
        return []
    try:
        series_service.link(session, acting, media.id, record.series, openlibrary_key=record.series_key,
                            position=record.series_position)
    except Refusal as refusal:
        return [f"It could not be put in the series “{record.series}”: {refusal.detail}"]
    return []


def get_work(session: Session, acting: Acting, record: Record, formats: Sequence[str]) -> list[Got]:
    """Make each format of the work ``record`` describes wanted. Refuses before writing anything when the formats are
    invalid (``media_kind_invalid``) or the title is (``media_title_invalid``); a media merged away is refused too."""
    kinds = clean_formats(formats)
    media_service.clean_title(record.title)
    work = f"openlibrary:{record.work}" if record.work else None
    got: list[Got] = []
    for kind in kinds:
        found = find(session, kind, record, work)
        if found is not None:
            merge.refuse_if_merged(session, found)
            if found.copies:
                got.append(Got(kind, found, HELD))
            elif found.wanted:
                got.append(Got(kind, found, ALREADY))
            else:
                fields.edit(session, acting, found.id, {"wanted": True})
                got.append(Got(kind, found, WANTED))
            got[-1].notes.extend(_link_series(session, acting, found, record))
            continue
        pairs: list[tuple[str, str]] = []
        isbn, asin = search.choose_isbn(record), record.asin
        if kind == search.BOOK and isbn:
            pairs.append(("isbn", isbn))
        if kind == search.AUDIOBOOK and asin:
            pairs.append(("asin", asin))
        pairs = [pair for pair in pairs if media_service.find_by_identifier(session, *pair) is None]
        made = media_service.create_media(session, acting, kind=kind, title=record.title, authors=record.authors,
                                          description=record.description, identifier_pairs=pairs, wanted=True,
                                          work=work)
        got.append(Got(kind, made, MADE))
        got[-1].notes.extend(_link_series(session, acting, made, record))
    return got


def record_of(*, title: str, authors: Sequence[str] | str = (), work: str | None = None, isbn: str | None = None,
              asin: str | None = None, series: str | None = None, series_position: float | None = None,
              series_key: str | None = None, description: str | None = None) -> Record:
    """A ``Record`` from what a form or the API sent about a pick (the same words a result carried). A work id, an ISBN
    or an ASIN that is not valid refuses (``identifier_invalid``)."""
    from ..library import identifiers

    pairs: list[tuple[str, str]] = []
    if work and work.strip():
        raw = work.strip().removeprefix("openlibrary:")
        pairs.append(identifiers.normalise("openlibrary", raw))
    if isbn and isbn.strip():
        pairs.append(identifiers.normalise("isbn", isbn))
    if asin and asin.strip():
        pairs.append(identifiers.normalise("asin", asin))
    names = media_service.clean_authors(authors)
    return Record(provider="Add page", title=title, authors=names, description=description, identifiers=pairs,
                  series=(series or "").strip() or None, series_position=series_position,
                  series_key=(series_key or "").strip().upper() or None if series else None)


__all__ = ["ALREADY", "Got", "HELD", "MADE", "SAID", "WANTED", "clean_formats", "find", "get_work", "record_of",
           "siblings"]
