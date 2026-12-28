"""What the OPDS catalogue shows and who may read it (#268, OPDS 1.2, ebooks only).

A reader app (KOReader, Moon+ Reader, Thorium) signs in with **HTTP Basic**: the user name is a member's name and the
password is one of that member's **read-only** API keys. A read-write key is refused, because a reader app keeps its
password in plain text on a phone; so is a member's own password, which is not a key at all. Failures are counted like
a failed API key (the address is slowed). The household's API switch turns the catalogue off with the API.

Only ebook copies appear. A download is a read through a key, so it is recorded on the provenance spine like any other
(who, through which key, which copy). Nothing here changes anything in the library.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..api import switch
from ..members import keys, throttle
from ..members.service import Acting
from ..provenance import recording
from ..provenance.models import Entity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, Through
from ..refusal import Refusal
from . import covers, files
from .kinds import MediaKind
from .models import AUTHOR_SEPARATOR, Copy, Media, Series, SeriesMembership
from .names import key_of

PAGE = 50
MIME = {"epub": "application/epub+zip", "pdf": "application/pdf", "mobi": "application/x-mobipocket-ebook",
        "azw3": "application/vnd.amazon.ebook", "azw": "application/vnd.amazon.ebook"}


# --- who may read ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reader:
    acting: Acting
    key_id: str


def _basic(header: str | None) -> tuple[str, str] | None:
    if not header:
        return None
    scheme, _, value = header.strip().partition(" ")
    if scheme.lower() != "basic" or not value.strip():
        return None
    try:
        name, _, secret = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return name, secret


def authenticate(session: Session, header: str | None, address: str) -> Reader:
    """The member and read-only key an OPDS request is made with, or the refusal that says why not. A refusal that
    counts against the address (a wrong key, a read-write key, another member's name) is committed first."""
    if not switch.enabled(session):
        raise Refusal("api_switched_off")  # before the key: nothing is tried, nothing is counted
    given = _basic(header)
    if given is None:
        raise Refusal("api_key_missing")
    name, secret = given
    try:
        found = keys.authenticate(session, f"Bearer {secret}", address)
        if found.scope is not keys.Scope.READ_ONLY:
            raise Refusal("opds_key_not_read_only", {"key_id": found.key_id})
        if key_of(found.member.name) != key_of(name):
            raise Refusal("opds_name_differs")
    except Refusal as refusal:
        if refusal.code in ("opds_key_not_read_only", "opds_name_differs"):
            throttle.fail(session, [(throttle.API_ADDRESS, address)])
        session.commit()  # the count of failures is kept even though the request is refused
        raise
    session.commit()
    return Reader(Acting.of(found.member, through=Through.API, key=found.recorded_key), found.key_id)


# --- what is shown --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class File:
    copy_id: int
    position: int
    format: str
    name: str
    mime: str


@dataclass(slots=True)
class Entry:
    media_id: int
    title: str
    authors: list[str]
    series: str | None
    position: float | None
    summary: str | None
    updated: datetime
    files: list[File] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Nav:
    """A link to another feed, in a navigation feed."""

    title: str
    href: str
    summary: str = ""


@dataclass(slots=True)
class Feed:
    title: str
    path: str
    entries: list
    #: ``navigation`` (links to other feeds) or ``acquisition`` (books with files).
    kind: str
    page: int = 1
    more: bool = False
    #: The text a search or an author page was made with, and the name it goes by in the address.
    query: str = ""
    param: str = "q"

    def href(self, page: int | None = None) -> str:
        """This feed's address at a page, carrying what it was made with (a search's text, an author's name)."""
        wanted = {self.param: self.query} if self.query else {}
        if (page or self.page) > 1:
            wanted["page"] = str(page or self.page)
        return self.path + ("?" + urlencode(wanted) if wanted else "")

    @property
    def next_href(self) -> str | None:
        return self.href(self.page + 1) if self.more else None


def root(session: Session) -> Feed:
    """The first feed: where to go (OPDS 1.2 section 2, a navigation feed)."""
    return Feed("LibraryAssembler", "/opds/", [
        Nav("Recently added", "/opds/new", "The newest ebooks first."),
        Nav("Authors", "/opds/authors", "Ebooks by author."),
        Nav("Series", "/opds/series", "Ebooks by series, in order."),
        Nav("Titles", "/opds/titles", "Every ebook, A to Z."),
    ], "navigation")


def _held():
    """The ids of ebook media that have a copy in the library: what the catalogue lists, and nothing else."""
    return (select(Media.id).join(Copy, Copy.media_id == Media.id)
            .where(Media.kind == MediaKind.BOOK.value, Media.merged_into_id.is_(None), Copy.state == "organized"))


def _newest():
    return (select(func.max(Copy.added_at)).where(Copy.media_id == Media.id, Copy.state == "organized")
            .scalar_subquery())


def _entry(media: Media) -> Entry:
    primary = next((place for place in media.series_memberships if place.is_primary), None)
    held = [copy for copy in media.copies if copy.state == "organized"]
    out = Entry(media.id, media.title, media.author_names, primary.series.name if primary else None,
                primary.position if primary else None, media.description,
                max((copy.added_at for copy in held), default=media.created_at))
    for copy in held:
        for part in copy.parts:
            out.files.append(File(copy.id, part.position, copy.format, part.path.rsplit("/", 1)[-1],
                                  MIME.get(copy.format, "application/octet-stream")))
    return out


def _books(session: Session, page: int, order: list, *where) -> tuple[list[Entry], bool]:
    """One page of ebooks that match, in the order given, and whether another page follows."""
    statement = (select(Media).where(Media.id.in_(_held()), *where).order_by(*order).limit(PAGE + 1)
                 .offset((page - 1) * PAGE)
                 .options(selectinload(Media.copies).selectinload(Copy.parts),
                          selectinload(Media.series_memberships).selectinload(SeriesMembership.series)))
    rows = list(session.scalars(statement))
    return [_entry(media) for media in rows[:PAGE]], len(rows) > PAGE


def _acquisition(session: Session, title: str, path: str, page: int, order: list, *where, query: str = "",
                 param: str = "q") -> Feed:
    entries, more = _books(session, page, order, *where)
    return Feed(title, path, entries, "acquisition", page, more, query, param)


def recent(session: Session, page: int = 1) -> Feed:
    return _acquisition(session, "Recently added", "/opds/new", page, [_newest().desc(), Media.id.desc()])


def titles(session: Session, page: int = 1) -> Feed:
    return _acquisition(session, "Titles", "/opds/titles", page, [Media.title_key, Media.id])


def search(session: Session, text: str, page: int = 1) -> Feed:
    text = text.strip()
    match = Media.title_key.contains(key_of(text)) | func.lower(Media.authors).contains(text.lower())
    return _acquisition(session, f"Search: {text}", "/opds/search", page, [Media.title_key, Media.id], match,
                        query=text)


def _author_counts(session: Session) -> dict[str, int]:
    counts: dict[str, int] = {}
    for authors in session.scalars(select(Media.authors).where(Media.id.in_(_held()))):
        for name in [piece for piece in (authors or "").split(AUTHOR_SEPARATOR) if piece]:
            counts[name] = counts.get(name, 0) + 1
    return counts


def authors(session: Session, page: int = 1) -> Feed:
    names = sorted(_author_counts(session).items(), key=lambda item: item[0].casefold())
    window = names[(page - 1) * PAGE:page * PAGE + 1]
    return Feed("Authors", "/opds/authors", [Nav(name, "/opds/author?" + urlencode({"name": name}),
                                                 f"{count} ebook{'s' if count != 1 else ''}")
                                             for name, count in window[:PAGE]], "navigation", page, len(window) > PAGE)


def author_books(session: Session, name: str, page: int = 1) -> Feed:
    return _acquisition(session, name, "/opds/author", page, [Media.title_key, Media.id],
                        func.lower(Media.authors).contains(name.lower()), query=name, param="name")


def series_list(session: Session, page: int = 1) -> Feed:
    held = (select(Series.id, Series.name, func.count(func.distinct(Media.id)))
            .join(SeriesMembership, SeriesMembership.series_id == Series.id)
            .join(Media, Media.id == SeriesMembership.media_id).where(Media.id.in_(_held()))
            .group_by(Series.id, Series.name).order_by(Series.name, Series.id)
            .limit(PAGE + 1).offset((page - 1) * PAGE))
    rows = session.execute(held).all()
    return Feed("Series", "/opds/series", [Nav(row[1], f"/opds/series/{row[0]}",
                                               f"{row[2]} ebook{'s' if row[2] != 1 else ''}") for row in rows[:PAGE]],
                "navigation", page, len(rows) > PAGE)


def series_books(session: Session, series_id: int, page: int = 1) -> Feed:
    found = session.get(Series, series_id)
    if found is None:
        raise Refusal("series_not_found", {"series_id": series_id})
    inside = select(SeriesMembership.media_id).where(SeriesMembership.series_id == series_id)
    order = [select(SeriesMembership.position).where(SeriesMembership.media_id == Media.id,
                                                     SeriesMembership.series_id == series_id).scalar_subquery(),
             Media.title_key, Media.id]
    return _acquisition(session, found.name, f"/opds/series/{series_id}", page, order, Media.id.in_(inside))


def cover(session: Session, media_id: int) -> Path:
    """The cover picture of an ebook in the catalogue, or ``Refusal`` (``media_not_found``)."""
    path = covers.cover_path(session, media_id) if session.scalar(select(Media.id).where(
        Media.id == media_id, Media.id.in_(_held()))) is not None else None
    if path is None:
        raise Refusal("media_not_found", {"media_id": media_id})
    return path


def download(session: Session, reader: Reader, copy_id: int, position: int):
    """The file of an ebook copy, for sending, and the read recorded on the spine (who, through which key, which copy).
    ``Refusal`` (``part_not_found``) for anything that is not an ebook part."""
    copy = session.get(Copy, copy_id)
    media = session.get(Media, copy.media_id) if copy is not None else None
    if media is None or media.kind != MediaKind.BOOK.value:
        raise Refusal("part_not_found", {"copy_id": copy_id, "position": position})
    path, name = files.part_file(session, copy_id, position)
    entity = session.scalar(select(Entity).where(Entity.kind == EntityKind.COPY.value,
                                                 Entity.subject_id == str(copy_id)).order_by(Entity.id.desc()))
    recording.record(session, ActivityKind.COPY_DOWNLOADED, reader.acting.actor, through=Through.API,
                     outcome=ActivityOutcome.SUCCEEDED, used=[entity] if entity is not None else [])
    session.commit()
    return path, name, MIME.get(copy.format, "application/octet-stream")


__all__ = ["Entry", "Feed", "File", "MIME", "Nav", "PAGE", "Reader", "author_books", "authors", "authenticate",
           "cover", "download", "recent", "root", "search", "series_books", "series_list", "titles"]
