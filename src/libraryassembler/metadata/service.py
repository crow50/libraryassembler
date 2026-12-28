"""Look a book up, and check a media against what a provider says (spec 4.4, #142).

``find`` asks the enabled providers, answering from the cache when it can and keeping every answer it fetches.
``refresh_media`` looks up a media by its ISBN and applies what comes back with #135's rule: a field a member set is
never touched. An outage raises ``ProviderUnavailable`` before anything is written.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy.orm import Session

from .. import version
from ..library import identifiers
from ..library import media as media_service
from ..library import merge
from ..library.models import Media
from ..members.service import Acting
from ..provenance import recording
from ..provenance.vocabulary import ActivityKind, ActivityOutcome
from ..refusal import Refusal
from ..settings import service as settings
from ..truth import chooser
from ..truth import isbn as isbn_rule
from . import cache
from . import audnexus, openlibrary
from .audnexus import Audnexus
from .openlibrary import OpenLibrary
from .providers import Provider, ProviderUnavailable, Record

EXTENSION_KEY = "metadata_providers"


def user_agent() -> str:
    """How the library introduces itself to a service: its name and version, and nothing about the household."""
    return f"LibraryAssembler/{version.current().commit}"


def registered() -> list[Provider]:
    """The providers this application can ask. A test puts fakes in ``app.extensions``."""
    extensions = current_app.extensions
    if EXTENSION_KEY not in extensions:
        extensions[EXTENSION_KEY] = [OpenLibrary(openlibrary.http_fetch(user_agent())),
                                     Audnexus(audnexus.http_fetch(user_agent()))]
    return extensions[EXTENSION_KEY]


def takes(provider: Provider) -> frozenset[str]:
    """What a provider can be asked: ``isbn``, ``asin`` and ``search``. A provider that does not say takes all three."""
    return getattr(provider, "takes", frozenset({"isbn", "asin", "search"}))


def enabled(session: Session) -> list[Provider]:
    return [provider for provider in registered() if settings.get(session, provider.setting)]


@dataclass(frozen=True, slots=True)
class Lookup:
    records: list[Record]
    #: True when every answer came from the cache and no service was asked.
    from_cache: bool


#: A series' list is kept a week: a new book in it should show up soon. A search for works is kept as long as any
#: answer.
SERIES_MAX_AGE = timedelta(days=7)


def _ask(session: Session, acting: Acting, providers: list[Provider], key: str, call, *, refresh: bool,
         now: datetime | None, max_age: timedelta = cache.MAX_AGE) -> Lookup:
    """Ask each provider (``call(provider)`` gives its records), from the cache when it can, recording what was fetched.
    Raises ``ProviderUnavailable`` if every one that was asked is down and nothing came back."""
    records: list[Record] = []
    fetched = False
    outages: list[ProviderUnavailable] = []
    for provider in providers:
        cached = None if refresh else cache.get(session, provider.name, key, now=now, max_age=max_age)
        if cached is not None:
            records.extend(cached)
            continue
        try:
            found = list(call(provider))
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


def find_works(session: Session, acting: Acting, text: str, *, refresh: bool = False,
               now: datetime | None = None) -> Lookup:
    """The works that match free text (a title, an author, a series), as the providers list them, each with its series
    and place when the provider says them. A provider that cannot search by free text is asked by title.

    Refuses (``lookup_empty``, ``metadata_providers_off``); raises ``ProviderUnavailable`` if none answered."""
    text = " ".join((text or "").split())
    if not text:
        raise Refusal("lookup_empty")
    providers = enabled(session)
    if not providers:
        raise Refusal("metadata_providers_off")
    providers = [provider for provider in providers if "search" in takes(provider)]

    def call(provider: Provider):
        works = getattr(provider, "works", None)
        return works(text) if works else provider.search(text, "")

    return _ask(session, acting, providers, f"works:{text.casefold()}", call, refresh=refresh, now=now)


def find_series(session: Session, acting: Acting, series_key: str, *, refresh: bool = False,
                now: datetime | None = None) -> Lookup:
    """Every work a provider lists in the series it calls ``series_key``, in reading order. Only a provider that lists
    series is asked; with none, the answer is empty (``from_cache`` is true: nobody was asked).

    Raises ``ProviderUnavailable`` if a provider that lists series was asked and none answered."""
    providers = [provider for provider in enabled(session) if getattr(provider, "series_works", None)]
    if not providers:
        return Lookup([], from_cache=True)
    return _ask(session, acting, providers, f"series:{series_key.upper()}",
                lambda provider: provider.series_works(series_key), refresh=refresh, now=now,
                max_age=SERIES_MAX_AGE)


def find_author_works(session: Session, acting: Acting, author_key: str, *, refresh: bool = False,
                      now: datetime | None = None) -> Lookup:
    """What the providers list under one author (Open Library's key, such as OL6982995A). Only a provider that lists
    an author's works is asked; with none, the answer is empty. Raises ``ProviderUnavailable`` if all that were asked
    are down."""
    providers = [provider for provider in enabled(session) if getattr(provider, "author_works", None)]
    if not providers:
        return Lookup([], from_cache=True)
    return _ask(session, acting, providers, f"author:{author_key.upper()}",
                lambda provider: provider.author_works(author_key), refresh=refresh, now=now,
                max_age=SERIES_MAX_AGE)


def find_authors(session: Session, name: str) -> list:
    """The authors the providers know by this name (a pick, never a silent match). Raises ``ProviderUnavailable`` when a
    provider that lists authors did not answer; with none switched on, the list is empty."""
    found = []
    outages = []
    providers = [provider for provider in enabled(session) if getattr(provider, "authors", None)]
    for provider in providers:
        try:
            found.extend(provider.authors(name))
        except ProviderUnavailable as outage:
            outages.append(outage)
    if outages and len(outages) == len(providers):
        raise outages[0]
    return found


def _key(isbn: str | None, title: str, authors: str, asin: str | None = None) -> str:
    if isbn:
        return f"isbn:{isbn}"
    if asin:
        return f"asin:{asin}"
    return f"search:{' '.join(title.casefold().split())}|{' '.join(authors.casefold().split())}"


def find(session: Session, acting: Acting, *, isbn: str | None = None, asin: str | None = None, title: str = "",
         authors: str = "", refresh: bool = False, now: datetime | None = None) -> Lookup:
    """Ask the enabled providers about an ISBN or a title (and authors); a cached answer is used unless ``refresh``.

    An ASIN is for audiobooks (Audnexus); an ISBN for books (Open Library). Refuses (``lookup_empty``,
    ``identifier_invalid``, ``metadata_providers_off``) before asking anyone. Raises
    ``ProviderUnavailable`` if no provider answered; a fetch that was made is recorded as a metadata fetch and its
    answer kept.
    """
    wanted = identifiers.normalise("isbn", isbn)[1] if isbn and isbn.strip() else None
    wanted_asin = identifiers.normalise("asin", asin)[1] if asin and asin.strip() else None
    title, authors = title.strip(), authors.strip()
    if not wanted and not wanted_asin and not (title or authors):
        raise Refusal("lookup_empty")
    providers = enabled(session)
    if not providers:
        raise Refusal("metadata_providers_off")
    kind_of_lookup = "isbn" if wanted else "asin" if wanted_asin else "search"
    providers = [provider for provider in providers if kind_of_lookup in takes(provider)]
    key = _key(wanted, title, authors, wanted_asin)
    records: list[Record] = []
    fetched = False
    outages: list[ProviderUnavailable] = []
    for provider in providers:
        cached = None if refresh else cache.get(session, provider.name, key, now=now)
        if cached is not None:
            records.extend(cached)
            continue
        try:
            if wanted or wanted_asin:
                record = provider.lookup_isbn(wanted) if wanted else provider.lookup_asin(wanted_asin)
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


@dataclass(slots=True)
class Refreshed:
    media: Media
    provider: str | None
    found: bool
    applied: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    #: Fields whose chosen value would rename filed copies, so it waits (ADR 0008).
    waiting: list[str] = field(default_factory=list)
    from_cache: bool = False
    series: str | None = None

    def say(self) -> str:
        """What happened, in a sentence or two."""
        if not self.found:
            return "No metadata service knows this ISBN. Nothing was changed."
        said = [f"{self.provider} {'know' if ' and ' in (self.provider or '') else 'knows'} this book."]
        said.append(f"Filled in: {', '.join(self.applied)}." if self.applied else "Nothing needed filling in.")
        if self.kept:
            said.append(f"Left as you set them: {', '.join(self.kept)}.")
        if self.waiting:
            said.append(f"Waiting, because the files are already filed under the old name: {', '.join(self.waiting)}.")
        return " ".join(said)


def refresh_media(session: Session, acting: Acting, media_id: int, *, refresh: bool = False) -> Refreshed:
    """Look a media up by its first ISBN and apply what the provider says to the fields no member has set."""
    media = merge.get_open(session, media_id)
    isbn = next((item.value for item in media.identifiers if item.scheme == "isbn"), None)
    asin = next((item.value for item in media.identifiers if item.scheme == "asin"), None)
    if isbn is None and asin is None:
        raise Refusal("media_no_isbn", {"title": media.title})
    # Every switched-on provider that can answer for an identifier the media has is asked (#266): Open Library by its
    # ISBN, and Audnexus by its ASIN for an audiobook (or for a media that has no ISBN). An ebook's ASIN is a Kindle
    # one, which an audiobook service cannot answer for, so a book with an ISBN is not asked by ASIN. What each says is
    # kept as claims and truth discovery picks, below.
    ask_asin = asin is not None and (media.kind == "audiobook" or isbn is None)
    lookups = []
    if isbn is not None:
        lookups.append(find(session, acting, isbn=isbn, asin=None, refresh=refresh))
    if ask_asin:
        lookups.append(find(session, acting, isbn=None, asin=asin, refresh=refresh))
    records = [record for lookup in lookups for record in lookup.records]
    from_cache = all(lookup.from_cache for lookup in lookups)
    if not records:
        return Refreshed(media, None, False, from_cache=from_cache)
    # The record the ISBN rule and the identifiers come from is the one for the identifier the media is looked up by
    # first: an audiobook by its ASIN when it has one, a book by its ISBN.
    lookup = lookups[-1] if ask_asin else lookups[0]
    record = (lookup.records or records)[0]
    providers = list(dict.fromkeys(item.provider for item in records))
    result = Refreshed(media, " and ".join(providers), True, from_cache=from_cache)
    # Truth discovery chooses each field from every kept claim about this media (ADR 0008): a field a member set is
    # never touched, a title or author that would rename filed copies waits, and what it chose says which records
    # supported it.
    for choice in chooser.choose_media(session, media.id):
        if choice.field == "series":
            if choice.status == chooser.APPLIED:
                result.applied.append("series")
                result.series = choice.value["name"]
            continue
        if choice.field not in ("title", "authors", "description"):
            continue
        {chooser.APPLIED: result.applied, chooser.KEPT: result.kept, chooser.UNCHANGED: result.unchanged,
         chooser.WAITING: result.waiting}[choice.status].append(choice.field)
    # Keep only the most relevant ISBN (#171): the provider's own ids all go in, the ISBNs only as the rule picks.
    chosen_isbn = isbn_rule.pick(session, media, lookup.records or records)
    media_service.add_identifiers(session, acting, media.id, [
        *[(scheme, value) for scheme, value in record.identifiers if scheme != "isbn"],
        *([("isbn", chosen_isbn)] if chosen_isbn else [])])
    media.unverified = False
    session.flush()
    return result


__all__ = ["EXTENSION_KEY", "Lookup", "Refreshed", "enabled", "find", "refresh_media", "registered", "user_agent"]
