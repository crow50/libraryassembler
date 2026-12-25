"""Browse the library: the list the home page shows, sorted, searched and paged (spec section 5, slice 5, #137).

One page of media of one kind, sorted by title, author or series, optionally narrowed by a search. Search looks at the
title, the authors and the primary series' name, every word having to match somewhere. It is a plain read: no
provenance, no changes.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlencode

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from .kinds import MediaKind
from .models import Copy, Media, Series, SeriesMembership

#: Media on a page of the library.
PAGE_SIZE = 50


class Sort(StrEnum):
    TITLE = "title"
    AUTHOR = "author"
    SERIES = "series"


@dataclass(frozen=True, slots=True)
class Row:
    id: int
    kind: str
    title: str
    authors: str
    #: "Stormlight Archive #2" or the series' name alone, from the primary series; ``None`` when it has none.
    series: str | None
    series_id: int | None
    held: bool
    wanted: bool


@dataclass(frozen=True, slots=True)
class Browse:
    rows: list[Row]
    kind: MediaKind | None
    sort: Sort
    query: str
    page: int
    pages: int
    total: int

    @property
    def has_previous(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    def query_string(self, page: int | None = None, **changes: str) -> str:
        """The query of a link to this list: the kind, sort and search it has now, with a page and any changes."""
        wanted = {"kind": self.kind.value if self.kind else "", "sort": self.sort.value, "q": self.query,
                  "page": str(page) if page and page > 1 else "", **changes}
        return urlencode({name: value for name, value in wanted.items() if value})


def _escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _primary():
    return and_(SeriesMembership.media_id == Media.id, SeriesMembership.is_primary)


def _match(statement: Select, query: str) -> Select:
    """Every word of the search has to be in the title, the authors or the primary series' name."""
    for word in query.split():
        like = f"%{_escape(word.casefold())}%"
        statement = statement.where(or_(func.lower(Media.title).like(like, escape="\\"),
                                        func.lower(Media.authors).like(like, escape="\\"),
                                        func.lower(Series.name).like(like, escape="\\")))
    return statement


def _order(sort: Sort) -> list:
    title = [func.lower(Media.title), Media.id]
    if sort is Sort.AUTHOR:
        return [func.lower(Media.authors), *title]
    if sort is Sort.SERIES:
        # Media in a series first, by series and place; then the rest by title.
        return [Series.name_key.is_(None), Series.name_key, SeriesMembership.position.is_(None),
                SeriesMembership.position, *title]
    return title


def _series_label(media: Media) -> str | None:
    entry = next((item for item in media.series_memberships if item.is_primary), None)
    if entry is None:
        return None
    if entry.position is None:
        return entry.series.name
    place = f"{entry.position:g}" + (f"-{entry.position_end:g}" if entry.position_end is not None else "")
    return f"{entry.series.name} #{place}"


def _kind(kind: str | MediaKind | None) -> MediaKind:
    try:
        return MediaKind(kind)
    except ValueError:
        return MediaKind.BOOK


def _page_number(page: str | int | None) -> int:
    try:
        return max(int(page or 1), 1)
    except (TypeError, ValueError):
        return 1


def _series_id(media: Media) -> int | None:
    entry = next((item for item in media.series_memberships if item.is_primary), None)
    return entry.series_id if entry else None


def browse(session: Session, kind: str | MediaKind | None, *, sort: str | Sort = Sort.TITLE, query: str = "",
           page: str | int | None = 1, wanted_only: bool = False, all_kinds: bool = False) -> Browse:
    """One page of the library. A kind, sort or page that is not valid is the default one, never an error.

    ``all_kinds`` ignores ``kind`` (the wanted list shows both).
    """
    try:
        chosen = Sort(sort)
    except ValueError:
        chosen = Sort.TITLE
    kind = None if all_kinds else _kind(kind)
    query = " ".join((query or "").split())[:200]
    statement = select(Media).where(Media.merged_into_id.is_(None)).outerjoin(SeriesMembership, _primary())
    statement = statement.outerjoin(Series, Series.id == SeriesMembership.series_id)
    if kind is not None:
        statement = statement.where(Media.kind == kind.value)
    if wanted_only:
        statement = statement.where(Media.wanted)
    statement = _match(statement, query)
    total = session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(_page_number(page), pages)
    media = session.scalars(
        statement.order_by(*_order(chosen)).limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE).options(
            selectinload(Media.copies), selectinload(Media.series_memberships).selectinload(SeriesMembership.series))
    ).all()
    rows = [Row(item.id, item.kind, item.title, ", ".join(item.author_names), _series_label(item),
                _series_id(item), bool(item.copies), item.wanted) for item in media]
    return Browse(rows, kind, chosen, query, page, pages, total)


def counts(session: Session) -> dict[MediaKind, int]:
    """How many media of each kind the library has."""
    counted = select(Media.kind, func.count(Media.id)).where(Media.merged_into_id.is_(None)).group_by(Media.kind)
    found = dict(session.execute(counted).all())
    return {kind: found.get(kind.value, 0) for kind in MediaKind}


def wanted_count(session: Session) -> int:
    return session.scalar(select(func.count(Media.id)).where(Media.wanted, Media.merged_into_id.is_(None))) or 0


def held_count(session: Session) -> int:
    return session.scalar(select(func.count(func.distinct(Copy.media_id)))) or 0


__all__ = ["Browse", "PAGE_SIZE", "Row", "Sort", "browse", "counts", "held_count", "wanted_count"]
