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

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Record":
        return cls(provider=data["provider"], title=data["title"], authors=list(data.get("authors", [])),
                   description=data.get("description"),
                   identifiers=[(scheme, value) for scheme, value in data.get("identifiers", [])],
                   year=data.get("year"), publisher=data.get("publisher"))

    @property
    def isbn(self) -> str | None:
        """The first ISBN the record lists, or ``None``."""
        return next((value for scheme, value in self.identifiers if scheme == "isbn"), None)


class Provider(Protocol):
    """What the library needs of a metadata service. Each is individually switchable (``enabled`` setting)."""

    #: How the service is named in History and on pages.
    name: str
    #: The household setting that switches it on or off.
    setting: str

    def lookup_isbn(self, isbn: str) -> Record | None:
        """The record for this ISBN-13, or ``None`` if the service does not know it."""

    def search(self, title: str, authors: str = "") -> Sequence[Record]:
        """The books that match, best first."""


__all__ = ["Provider", "ProviderUnavailable", "Record"]
