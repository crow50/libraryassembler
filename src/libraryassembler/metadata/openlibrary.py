"""Open Library as a metadata provider: ISBN lookup and book search through its current endpoints (spec 4.4, #142).

It uses ``/search.json`` (one request gives the title, authors, ISBNs and work id) and ``/works/<id>.json`` for the
description; not the deprecated ``/api/books``. It needs no account. Requests go through one ``Fetch`` function, so a
test hands in a fake and the library never needs the network to be tested, and are paced (``Pacer``) to one a second.
"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from ..library import identifiers
from ..refusal import Refusal
from .http import TIMEOUT_SECONDS, Fetch, Pacer, make_fetch
from .providers import AuthorHit, ProviderUnavailable, Record

BASE = "https://openlibrary.org"
NAME = "Open Library"
#: The fields asked of the search, which keeps the answer small.
SEARCH_FIELDS = ("key,title,subtitle,author_name,first_publish_year,publisher,isbn,"
                 "editions,editions.isbn,editions.publisher,editions.publish_date")
#: Candidates a search returns.
SEARCH_LIMIT = 8
#: What a free-text search for works asks, and how many works it returns: no edition blocks, which are heavy.
WORK_FIELDS = ("key,title,subtitle,author_name,first_publish_year,isbn,edition_count,language,"
               "series_key,series_name,series_position")
#: An author's works come a hundred to a request.
AUTHOR_LIMIT = 100
_AUTHOR_KEY = re.compile(r"OL[0-9]{1,12}A")
WORKS_LIMIT = 20
#: A series is listed whole; the largest ones run to a few dozen works.
SERIES_LIMIT = 60
_SERIES_KEY = re.compile(r"OL[0-9]{1,12}L")


def http_fetch(user_agent: str, pacer: Pacer | None = None) -> Fetch:
    """The real thing: a paced GET of Open Library's own addresses that says who is asking."""
    return make_fetch(NAME, BASE, user_agent, pacer)


def _description(value: Any) -> str | None:
    """A work's description is text, or an object with a ``value``."""
    if isinstance(value, dict):
        value = value.get("value")
    return value.strip() or None if isinstance(value, str) else None


def _isbns(values: Any) -> list[tuple[str, str]]:
    """The ISBNs of a result as ISBN-13s, once each, in the order given; the ones that are not valid are dropped."""
    found: list[tuple[str, str]] = []
    for value in values if isinstance(values, list) else []:
        try:
            pair = identifiers.normalise("isbn", str(value))
        except Refusal:
            continue
        if pair not in found:
            found.append(pair)
    return found


def _editions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The editions a search result describes (the best match for the query): their ISBN-13s, publishers and year."""
    block = doc.get("editions")
    found: list[dict[str, Any]] = []
    for edition in (block.get("docs") if isinstance(block, dict) else None) or []:
        if not isinstance(edition, dict):
            continue
        published = next((match.group(0) for text in edition.get("publish_date") or []
                          if (match := re.search(r"\d{4}", str(text)))), None)
        found.append({"isbns": [value for _, value in _isbns(edition.get("isbn"))],
                      "publishers": [str(name) for name in edition.get("publisher") or []],
                      "year": int(published) if published else None})
    return found


def _first(value: Any) -> str | None:
    """Open Library gives a field that can hold several as a list; the first text in it, or ``None``."""
    items = value if isinstance(value, list) else [value]
    for item in items:
        if isinstance(item, (str, int, float)) and not isinstance(item, bool) and str(item).strip():
            return str(item).strip()
    return None


def _series(doc: dict[str, Any]) -> tuple[str | None, float | None, str | None]:
    """``(name, place, key)`` of the series a result says it is in. A place that is not a number is left out."""
    name, key = _first(doc.get("series_name")), _first(doc.get("series_key"))
    if key is not None and not _SERIES_KEY.fullmatch(key.upper()):
        key = None
    place = _first(doc.get("series_position"))
    try:
        number = float(place.replace(",", ".")) if place else None
    except ValueError:
        number = None
    if number is not None and not 0 <= number <= 100000:
        number = None
    return name, number, key.upper() if key else None


def _record(doc: dict[str, Any], description: str | None = None) -> Record | None:
    title = str(doc.get("title") or "").strip()
    if not title:
        return None
    subtitle = str(doc.get("subtitle") or "").strip()
    pairs = _isbns(doc.get("isbn"))
    work = str(doc.get("key") or "").removeprefix("/works/")
    if work:
        try:
            pairs.insert(0, identifiers.normalise("openlibrary", work))
        except Refusal:
            pass
    publishers = doc.get("publisher")
    year = doc.get("first_publish_year")
    series, place, series_key = _series(doc)
    count = doc.get("edition_count")
    languages = [str(code).lower() for code in doc.get("language") or [] if isinstance(code, str)]
    return Record(
        provider=NAME, title=f"{title}: {subtitle}" if subtitle else title,
        authors=[str(name).strip() for name in doc.get("author_name") or [] if str(name).strip()],
        description=description, identifiers=pairs, year=year if isinstance(year, int) else None,
        publisher=str(publishers[0]) if isinstance(publishers, list) and publishers else None,
        series=series, series_position=place if series else None, series_key=series_key if series else None,
        edition_count=count if isinstance(count, int) and not isinstance(count, bool) else None,
        languages=languages, editions=_editions(doc))


class OpenLibrary:
    name = NAME
    setting = "open_library_enabled"
    takes = frozenset({"isbn", "search"})

    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch

    def _search(self, fields: str = SEARCH_FIELDS, limit: int = SEARCH_LIMIT, **query: str) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode({**query, "fields": fields, "limit": limit})
        answer = self._fetch(f"{BASE}/search.json?{params}")
        docs = answer.get("docs") if isinstance(answer, dict) else None
        if not isinstance(docs, list):
            raise ProviderUnavailable(NAME, "it sent something the library does not understand")
        return [doc for doc in docs if isinstance(doc, dict)]

    def _work_description(self, key: str) -> str | None:
        if not key.startswith("/works/"):
            return None
        answer = self._fetch(f"{BASE}{key}.json")
        return _description(answer.get("description")) if isinstance(answer, dict) else None

    def lookup_asin(self, asin: str) -> Record | None:
        """Open Library does not know ASINs."""
        return None

    def lookup_isbn(self, isbn: str) -> Record | None:
        docs = self._search(isbn=isbn)
        if not docs:
            return None
        record = _record(docs[0], self._work_description(str(docs[0].get("key") or "")))
        if record is None:
            return None
        # The record is for the ISBN asked for, whichever other ISBNs the work lists: the work's id, then that ISBN.
        wanted = ("isbn", isbn)
        rest = [pair for pair in record.identifiers if pair != wanted]
        ordered = [pair for pair in rest if pair[0] != "isbn"] + [wanted] + [pair for pair in rest if pair[0] == "isbn"]
        return replace(record, identifiers=ordered)

    def search(self, title: str = "", authors: str = "") -> Sequence[Record]:
        """Books by title, by author, or both. A title that finds nothing is tried once more as a general query, so a
        name typed where the title goes (James Corey) still finds the author's books (#194)."""
        query = {name: text.strip() for name, text in (("title", title), ("author", authors)) if text.strip()}
        docs = self._search(**query)
        if not docs and query.keys() == {"title"}:
            docs = self._search(q=query["title"])
        return [record for record in (_record(doc) for doc in docs) if record is not None]

    def works(self, text: str) -> Sequence[Record]:
        """The works that match free text (a title, an author, a series, or a mix), best first, each with the series and
        place Open Library gives it. One request, no edition blocks."""
        text = " ".join(text.split())
        if not text:
            return []
        docs = self._search(WORK_FIELDS, WORKS_LIMIT, q=text)
        return [record for record in (_record(doc) for doc in docs) if record is not None]

    def authors(self, name: str) -> Sequence[AuthorHit]:
        """The authors Open Library knows by this name, best known first. Several people share a name."""
        name = " ".join(name.split())
        if not name:
            return []
        answer = self._fetch(f"{BASE}/search/authors.json?{urllib.parse.urlencode({'q': name, 'limit': 10})}")
        docs = answer.get("docs") if isinstance(answer, dict) else None
        if not isinstance(docs, list):
            raise ProviderUnavailable(NAME, "it sent something the library does not understand")
        found = []
        for doc in docs:
            key = str(doc.get("key") or "").removeprefix("/authors/").upper() if isinstance(doc, dict) else ""
            if _AUTHOR_KEY.fullmatch(key) and str(doc.get("name") or "").strip():
                count = doc.get("work_count")
                top = doc.get("top_work")
                found.append(AuthorHit(NAME, key, str(doc["name"]).strip(), count if isinstance(count, int) else 0,
                                       str(top).strip() if isinstance(top, str) and top.strip() else None))
        return sorted(found, key=lambda hit: -hit.work_count)

    def author_works(self, author_key: str) -> Sequence[Record]:
        """What Open Library lists under one author, newest first, a hundred at most. It is not a bibliography."""
        key = (author_key or "").strip().upper()
        if not _AUTHOR_KEY.fullmatch(key):
            return []
        docs = self._search(WORK_FIELDS, AUTHOR_LIMIT, q=f"author_key:{key}", sort="new")
        return [record for record in (_record(doc) for doc in docs) if record is not None]

    def series_works(self, series_key: str) -> Sequence[Record]:
        """Every work Open Library lists in one series, in reading order (the ones with no place last)."""
        key = (series_key or "").strip().upper()
        if not _SERIES_KEY.fullmatch(key):
            return []
        docs = self._search(WORK_FIELDS, SERIES_LIMIT, q=f"series_key:{key}")
        records = [record for record in (_record(doc) for doc in docs)
                   if record is not None and record.series_key == key]
        return sorted(records, key=lambda record: (record.series_position is None, record.series_position or 0.0,
                                                   record.title.casefold()))


__all__ = ["BASE", "Fetch", "NAME", "OpenLibrary", "Pacer", "SEARCH_LIMIT", "TIMEOUT_SECONDS", "http_fetch"]
