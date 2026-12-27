"""The metadata provider interface (spec 4.4, #142).

A provider answers two questions: what does it know about this ISBN, and which books match this title and author. It
answers with ``Record``s: the extracted claims (title, authors, description, ids), never the raw response, which is
cache and not provenance (ADR 0003). A provider that cannot answer raises ``ProviderUnavailable``: an outage is not a
failure of the library and not a refusal, so it has no reason code (``reasons.py``); the caller says the service did
not answer and changes nothing.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


class ProviderUnavailable(Exception):
    """The service did not answer, answered with an error, or sent something unreadable. Nothing was changed."""

    def __init__(self, provider: str, why: str = "") -> None:
        self.provider = provider
        self.why = why
        detail = f" ({why})" if why else ""
        super().__init__(f"{provider} did not answer{detail}. Nothing was changed; try again later.")


@dataclass(frozen=True, slots=True)
class Record:
    """What a provider says about one book: the claims it makes, with who made them."""

    provider: str
    title: str
    authors: list[str] = field(default_factory=list)
    description: str | None = None
    #: ``(scheme, value)`` pairs in the library's identifier schemes: the provider's own id and any ISBNs.
    identifiers: list[tuple[str, str]] = field(default_factory=list)
    year: int | None = None
    publisher: str | None = None
    #: What an audiobook service adds: who reads it, how long it is, and the series it belongs to.
    narrators: list[str] = field(default_factory=list)
    runtime_seconds: int | None = None
    series: str | None = None
    series_position: float | None = None
    series_asin: str | None = None
    #: The provider's own key for the series (Open Library's ``OL334747L``), which lists the whole series.
    series_key: str | None = None
    #: How many editions the provider knows of the work: a hint for which of two results is the real book.
    edition_count: int | None = None
    #: The language codes the provider gives the work ("eng"); empty when it does not say.
    languages: list[str] = field(default_factory=list)
    #: What a provider says of particular editions: ``{"isbns": [...], "publishers": [...], "year": 1987}``. It lets
    #: a media keep the ISBN of the edition that matches its file (#171).
    editions: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Record":
        return cls(provider=data["provider"], title=data["title"], authors=list(data.get("authors", [])),
                   description=data.get("description"),
                   identifiers=[(scheme, value) for scheme, value in data.get("identifiers", [])],
                   year=data.get("year"), publisher=data.get("publisher"), narrators=list(data.get("narrators", [])),
                   runtime_seconds=data.get("runtime_seconds"), series=data.get("series"),
                   series_position=data.get("series_position"), series_asin=data.get("series_asin"),
                   series_key=data.get("series_key"), edition_count=data.get("edition_count"),
                   languages=list(data.get("languages", [])),
                   editions=list(data.get("editions", [])))

    @property
    def asin(self) -> str | None:
        """The first ASIN the record lists, or ``None``."""
        return next((value for scheme, value in self.identifiers if scheme == "asin"), None)

    @property
    def work(self) -> str | None:
        """The provider's id for the work (an Open Library ``OL...W``), or ``None``."""
        return next((value for scheme, value in self.identifiers if scheme == "openlibrary"), None)

    @property
    def isbn(self) -> str | None:
        """The first ISBN the record lists, or ``None``."""
        return next((value for scheme, value in self.identifiers if scheme == "isbn"), None)


@dataclass(frozen=True, slots=True)
class AuthorHit:
    """An author a provider knows by a name: several people share one, so a follow is a pick among these."""

    provider: str
    key: str
    name: str
    work_count: int
    top_work: str | None


class Provider(Protocol):
    """What the library needs of a metadata service. Each is individually switchable (``enabled`` setting)."""

    #: How the service is named in History and on pages.
    name: str
    #: The household setting that switches it on or off.
    setting: str
    #: What it can be asked: any of ``isbn``, ``asin`` and ``search``. A provider that does not say takes all three.
    takes: frozenset[str]

    def lookup_isbn(self, isbn: str) -> Record | None:
        """The record for this ISBN-13, or ``None`` if the service does not know it (or does not take ISBNs)."""

    def lookup_asin(self, asin: str) -> Record | None:
        """The record for this ASIN, or ``None`` if the service does not know it (or does not take ASINs)."""

    def search(self, title: str = "", authors: str = "") -> Sequence[Record]:
        """The books that match a title, an author or both (at least one is given), best first."""

    # Two more questions a provider may answer (optional: ``getattr`` finds out). A provider without them is asked
    # through ``search``, and a series is then not listed.
    #
    #   works(text) -> Sequence[Record]         works that match free text: a title, an author or a series
    #   series_works(series_key) -> Sequence[Record]   every work the provider lists in one series
    #   authors(name) -> Sequence[AuthorHit]    the authors it knows by that name
    #   author_works(author_key) -> Sequence[Record]   what it lists under one author (noisy: translations, sets)


__all__ = ["AuthorHit", "Provider", "ProviderUnavailable", "Record"]
