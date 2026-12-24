"""Look a book up, and check a media against what a provider says (spec 4.4, #142).

``find`` asks the enabled providers, answering from the cache when it can and keeping every answer it fetches.
``refresh_media`` looks up a media by its ISBN and applies what comes back with #135's rule: a field a member set is
never touched. An outage raises ``ProviderUnavailable`` before anything is written.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from flask import current_app
from sqlalchemy.orm import Session

from .. import version
from ..library import fields, identifiers
from ..library import media as media_service
from ..library.models import Media
from ..members.service import Acting
from ..provenance import recording
from ..provenance.vocabulary import ActivityKind, ActivityOutcome
from ..refusal import Refusal
from ..settings import service as settings
from . import cache
from .openlibrary import OpenLibrary, http_fetch
from .providers import Provider, ProviderUnavailable, Record

EXTENSION_KEY = "metadata_providers"


def user_agent() -> str:
    """How the library introduces itself to a service: its name and version, and nothing about the household."""
    return f"LibraryAssembler/{version.current().commit}"


def registered() -> list[Provider]:
    """The providers this application can ask. A test puts fakes in ``app.extensions``."""
    extensions = current_app.extensions
    if EXTENSION_KEY not in extensions:
        extensions[EXTENSION_KEY] = [OpenLibrary(http_fetch(user_agent()))]
    return extensions[EXTENSION_KEY]


def enabled(session: Session) -> list[Provider]:
    return [provider for provider in registered() if settings.get(session, provider.setting)]


@dataclass(frozen=True, slots=True)
class Lookup:
    records: list[Record]
    #: True when every answer came from the cache and no service was asked.
    from_cache: bool


def _key(isbn: str | None, title: str, authors: str) -> str:
    if isbn:
        return f"isbn:{isbn}"
    return f"search:{' '.join(title.casefold().split())}|{' '.join(authors.casefold().split())}"


def find(session: Session, acting: Acting, *, isbn: str | None = None, title: str = "", authors: str = "",
         refresh: bool = False, now: datetime | None = None) -> Lookup:
    """Ask the enabled providers about an ISBN or a title (and authors); a cached answer is used unless ``refresh``.

    Refuses (``lookup_empty``, ``identifier_invalid``, ``metadata_providers_off``) before asking anyone. Raises
    ``ProviderUnavailable`` if no provider answered; a fetch that was made is recorded as a metadata fetch and its
    answer kept.
    """
    wanted = identifiers.normalise("isbn", isbn)[1] if isbn and isbn.strip() else None
    title, authors = title.strip(), authors.strip()
    if not wanted and not title:
        raise Refusal("lookup_empty")
    providers = enabled(session)
    if not providers:
        raise Refusal("metadata_providers_off")
    key = _key(wanted, title, authors)
    records: list[Record] = []
    fetched = False
    outages: list[ProviderUnavailable] = []
    for provider in providers:
        cached = None if refresh else cache.get(session, provider.name, key, now=now)
        if cached is not None:
            records.extend(cached)
            continue
        try:
            if wanted:
                record = provider.lookup_isbn(wanted)
                found = [record] if record else []
            else:
                found = list(provider.search(title, authors))
        except ProviderUnavailable as outage:
            outages.append(outage)
            continue
        fetched = True
        records.extend(found)
        if found:
            cache.put(session, provider.name, key, found, now=now)
        recording.record(session, ActivityKind.METADATA_FETCH, acting.actor, through=acting.through,
                         outcome=ActivityOutcome.SUCCEEDED, services=[recording.service(provider.name)], now=now)
    if outages and len(outages) == len(providers) and not records:
        raise outages[0]
    return Lookup(records, from_cache=not fetched)


@dataclass(frozen=True, slots=True)
class Refreshed:
    media: Media
    provider: str | None
    found: bool
    applied: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    from_cache: bool = False

    def say(self) -> str:
        """What happened, in a sentence or two."""
        if not self.found:
            return "No metadata service knows this ISBN. Nothing was changed."
        said = [f"{self.provider} knows this book."]
        said.append(f"Filled in: {', '.join(self.applied)}." if self.applied else "Nothing needed filling in.")
        if self.kept:
            said.append(f"Left as you set them: {', '.join(self.kept)}.")
        return " ".join(said)


def refresh_media(session: Session, acting: Acting, media_id: int, *, refresh: bool = False) -> Refreshed:
    """Look a media up by its first ISBN and apply what the provider says to the fields no member has set."""
    media = media_service.get(session, media_id)
    isbn = next((item.value for item in media.identifiers if item.scheme == "isbn"), None)
    if isbn is None:
        raise Refusal("media_no_isbn", {"title": media.title})
    lookup = find(session, acting, isbn=isbn, refresh=refresh)
    if not lookup.records:
        return Refreshed(media, None, False, from_cache=lookup.from_cache)
    record = lookup.records[0]
    provider = recording.service(record.provider)
    result = Refreshed(media, record.provider, True, from_cache=lookup.from_cache)
    for name, value in (("title", record.title), ("authors", record.authors), ("description", record.description)):
        if value in (None, "", []):
            continue
        if fields.clean(name, value) == fields.current(media, name):
            result.unchanged.append(name)
        elif fields.member_set(session, media, name):
            result.kept.append(name)
        else:
            fields.apply_provider_value(session, media.id, name, value, provider)
            result.applied.append(name)
    for scheme, value in record.identifiers:
        try:
            media_service.add_identifier(session, acting, media.id, scheme, value)
        except Refusal:
            continue  # another media holds it, or the provider's form of it is not one the library takes
    media.unverified = False
    session.flush()
    return result


__all__ = ["EXTENSION_KEY", "Lookup", "Refreshed", "enabled", "find", "refresh_media", "registered", "user_agent"]
