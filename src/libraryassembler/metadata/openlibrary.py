"""Open Library as a metadata provider: ISBN lookup and book search through its current endpoints (spec 4.4, #142).

It uses ``/search.json`` (one request gives the title, authors, ISBNs and work id) and ``/works/<id>.json`` for the
description; not the deprecated ``/api/books``. It needs no account. Requests go through one ``Fetch`` function, so a
test hands in a fake and the library never needs the network to be tested, and are paced (``Pacer``) to one a second.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

from ..library import identifiers
from ..refusal import Refusal
from .providers import ProviderUnavailable, Record

BASE = "https://openlibrary.org"
NAME = "Open Library"
#: How long a request may take before the service counts as not answering.
TIMEOUT_SECONDS = 10
#: The fields asked of the search, which keeps the answer small.
SEARCH_FIELDS = "key,title,subtitle,author_name,first_publish_year,publisher,isbn"
#: Candidates a search returns.
SEARCH_LIMIT = 8

#: Fetch a URL and give back the decoded JSON, ``None`` for a 404, or raise ``ProviderUnavailable``.
Fetch = Callable[[str], Any]


class Pacer:
    """Keeps requests at least ``interval`` seconds apart, across threads (Open Library asks for one a second)."""

    def __init__(self, interval: float = 1.0, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.interval, self._clock, self._sleep = interval, clock, sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if now < self._next:
                self._sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


def http_fetch(user_agent: str, pacer: Pacer | None = None) -> Fetch:
    """The real thing: a paced GET that says who is asking (the library and its version, nothing else)."""
    pacer = pacer or Pacer()

    def fetch(url: str) -> Any:
        # Every URL is built here from BASE and encoded values; this refuses anything else, so no value can turn the
        # request into a file:// or another host's.
        if not url.startswith(BASE + "/"):
            raise ValueError(f"not an Open Library address: {url!r}")
        pacer.wait()
        request = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": "application/json"})
        try:
            # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # https only: see above
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise ProviderUnavailable(NAME, f"it answered {error.code}") from error
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            raise ProviderUnavailable(NAME, "it could not be reached or sent something unreadable") from error

    return fetch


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
    return Record(
        provider=NAME, title=f"{title}: {subtitle}" if subtitle else title,
        authors=[str(name).strip() for name in doc.get("author_name") or [] if str(name).strip()],
        description=description, identifiers=pairs, year=year if isinstance(year, int) else None,
        publisher=str(publishers[0]) if isinstance(publishers, list) and publishers else None)


class OpenLibrary:
    name = NAME
    setting = "open_library_enabled"

    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch

    def _search(self, **query: str) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode({**query, "fields": SEARCH_FIELDS, "limit": SEARCH_LIMIT})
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

    def search(self, title: str, authors: str = "") -> Sequence[Record]:
        query = {"title": title}
        if authors.strip():
            query["author"] = authors.strip()
        return [record for record in (_record(doc) for doc in self._search(**query)) if record is not None]


__all__ = ["BASE", "Fetch", "NAME", "OpenLibrary", "Pacer", "SEARCH_LIMIT", "http_fetch"]
