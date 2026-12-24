"""Audnexus as a metadata provider: audiobooks by ASIN (spec 4.4, #163).

It needs no account and answers one question, ``GET /books/<asin>``: title, authors, narrators, description,
publisher, release date, length in minutes, the book's ISBN when it has one, and the series with its position and
the series' own ASIN. It cannot search, so ``search`` is empty and ``lookup_isbn`` knows nothing. Its public instance
has no documented limits or terms, so requests are paced like Open Library's and an answer is cached for 90 days.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from ..library import identifiers
from ..refusal import Refusal
from .http import Fetch, Pacer, make_fetch
from .providers import ProviderUnavailable, Record

BASE = "https://api.audnex.us"
NAME = "Audnexus"
_TAGS = re.compile(r"<[^>]+>")


def http_fetch(user_agent: str, pacer: Pacer | None = None) -> Fetch:
    return make_fetch(NAME, BASE, user_agent, pacer)


def _names(entries: Any) -> list[str]:
    names: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        name = " ".join(str(entry.get("name") or "").split()) if isinstance(entry, dict) else ""
        if name and name not in names:
            names.append(name)
    return names


def _text(value: Any) -> str | None:
    """Plain text from a field that may carry HTML tags."""
    if not isinstance(value, str):
        return None
    text = " ".join(_TAGS.sub(" ", value).split())
    return text or None


def _series(entry: Any) -> tuple[str | None, float | None, str | None]:
    if not isinstance(entry, dict):
        return None, None, None
    name = " ".join(str(entry.get("name") or "").split()) or None
    try:
        position = float(entry["position"]) if entry.get("position") not in (None, "") else None
    except (TypeError, ValueError):
        position = None
    try:
        asin = identifiers.normalise("asin", str(entry.get("asin") or ""))[1] if entry.get("asin") else None
    except Refusal:
        asin = None
    return name, position, asin


def _record(data: dict[str, Any]) -> Record | None:
    title = " ".join(str(data.get("title") or "").split())
    if not title:
        return None
    pairs: list[tuple[str, str]] = []
    for scheme, value in (("asin", data.get("asin")), ("isbn", data.get("isbn"))):
        if value:
            try:
                pairs.append(identifiers.normalise(scheme, str(value)))
            except Refusal:
                continue
    released = str(data.get("releaseDate") or "")
    minutes = data.get("runtimeLengthMin")
    name, position, series_asin = _series(data.get("seriesPrimary"))
    return Record(
        provider=NAME, title=title, authors=_names(data.get("authors")), narrators=_names(data.get("narrators")),
        description=_text(data.get("description")) or _text(data.get("summary")), identifiers=pairs,
        year=int(released[:4]) if released[:4].isdigit() else None,
        publisher=" ".join(str(data.get("publisherName") or "").split()) or None,
        runtime_seconds=int(minutes) * 60 if isinstance(minutes, int) and minutes > 0 else None,
        series=name, series_position=position, series_asin=series_asin)


class Audnexus:
    name = NAME
    setting = "audnexus_enabled"
    takes = frozenset({"asin"})

    def __init__(self, fetch: Fetch) -> None:
        self._fetch = fetch

    def lookup_asin(self, asin: str) -> Record | None:
        data = self._fetch(f"{BASE}/books/{asin}")
        if data is None:
            return None
        if not isinstance(data, dict):
            raise ProviderUnavailable(NAME, "it sent something the library does not understand")
        return _record(data)

    def lookup_isbn(self, isbn: str) -> Record | None:
        return None

    def search(self, title: str, authors: str = "") -> Sequence[Record]:
        return []


__all__ = ["Audnexus", "BASE", "NAME", "http_fetch"]
