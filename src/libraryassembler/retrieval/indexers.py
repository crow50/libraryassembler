"""Talking to indexers: Newznab and Torznab searches, Prowlarr's list, and what a failure does (spec 4.6, #200).

**Searching.** A search is a GET of the indexer's own endpoint with the key in the query, answered with an RSS document.
``caps`` says what the indexer can do (whether it takes a book search with a title and an author, how many results it
gives, which categories it has); ``search`` asks for a kind's categories, with a book search when the indexer advertises
one and a free query otherwise, and answers ``Candidate`` records. Nothing here judges a candidate: that is the next
ticket. Edition constraints are not in the query.

**Prowlarr** is read, never changed: its address and key are two settings, its ``/api/v1/indexer`` list is refreshed
(daily by the worker, or by the admin), each of its indexers is used through its own endpoint ``{prowlarr}/{id}/api``
with Prowlarr's key (kept in the settings, never copied to the indexer row), and one Prowlarr stops listing is switched
off and marked, never deleted.

**Failure** is a state on the indexer, not an exception for the caller to remember: ``searched`` runs a search through
``Outcome`` handling, so a timeout or an error pauses the indexer with backoff 15 minutes, 1 hour, 6 hours, 24 hours and
it comes back by itself when ``next_try`` passes; refused credentials or a suspended account switch it off for a
person; an answer resets the backoff. A keyless message is all that is ever recorded or shown (see ``http.py``).
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlencode
from xml.etree import ElementTree

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import reasons
from ..library.kinds import MediaKind
from ..provenance import recording
from ..provenance.models import Activity
from ..provenance.recording import Actor, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, Through
from ..settings import service as settings
from . import http
from .http import Transport, Unreachable
from .models import Indexer, IndexerSource, State

#: How long a paused indexer waits after each failure in a row (spec 4.6); the last step repeats.
BACKOFF = (timedelta(minutes=15), timedelta(hours=1), timedelta(hours=6), timedelta(hours=24))
#: A response over this size, or with a document type declaration, is not read: an indexer sends neither.
MAX_XML_BYTES = http.MAX_BYTES
#: The least gap between two requests to one indexer, unless its own limits say more (spec 4.6: honour its limits).
MIN_GAP_SECONDS = 1.0

_NEWZNAB = "{http://www.newznab.com/DTD/2010/feeds/attributes/}"
_TORZNAB = "{http://torznab.com/schemas/2015/feed}"


# --- what an indexer sends ------------------------------------------------------------------------------------------


class IndexerError(Exception):
    """An indexer said no, in words that are safe to show. ``severity`` decides what the library does about it."""

    TRANSIENT = "transient"  # pause with backoff
    AUTH = "auth"  # switch off: the credentials were refused
    SUSPENDED = "suspended"  # switch off: the account is suspended

    def __init__(self, message: str, severity: str = TRANSIENT) -> None:
        super().__init__(message)
        self.severity = severity


@dataclass(frozen=True, slots=True)
class Candidate:
    """One release an indexer offered: what it says about itself, before anybody has judged it."""

    title: str
    guid: str
    link: str  # the NZB, torrent or magnet link to hand a client
    size: int | None
    categories: tuple[int, ...]
    published: datetime | None
    protocol: str
    seeders: int | None = None
    peers: int | None = None
    infohash: str | None = None
    #: 0 not protected, 1 maybe, 2 protected (Newznab's ``password`` attribute); ``None`` when it did not say.
    password: int | None = None
    grabs: int | None = None
    #: Torznab's own seed goal, when the indexer gives one: ratio, and minimum seed time in seconds.
    minimum_ratio: float | None = None
    minimum_seed_seconds: int | None = None
    attributes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Caps:
    """What an indexer advertised: the page size and whether a book search takes a title and an author."""

    limit_default: int = 100
    limit_max: int = 100
    book_search: bool = False
    book_params: tuple[str, ...] = ()
    search: bool = True
    categories: tuple[int, ...] = ()


def _read(data: bytes) -> ElementTree.Element:
    if len(data) > MAX_XML_BYTES or re.search(rb"<!(DOCTYPE|ENTITY)", data[:4096], re.IGNORECASE):
        raise IndexerError("it sent a document the library will not read")
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError:
        raise IndexerError("it did not send a feed the library can read") from None


def _error_in(root: ElementTree.Element) -> None:
    """A Newznab ``<error code= description=/>`` becomes an ``IndexerError`` of the right severity."""
    if root.tag != "error":
        return
    code = int(root.get("code", "900")) if (root.get("code", "") or "900").isdigit() else 900
    words = (root.get("description") or "no reason given")[:120]
    if code == 101:
        raise IndexerError(f"its account is suspended ({words})", IndexerError.SUSPENDED)
    if 100 <= code <= 199:
        raise IndexerError(f"it refused the credentials ({words})", IndexerError.AUTH)
    raise IndexerError(f"it answered with an error {code} ({words})")


def parse_caps(data: bytes) -> Caps:
    """The capabilities document of ``t=caps``."""
    root = _read(data)
    _error_in(root)
    if root.tag != "caps":
        raise IndexerError("it did not send its capabilities")
    limits = root.find("limits")
    default = _int(limits.get("default")) or 100 if limits is not None else 100
    maximum = _int(limits.get("max")) or default if limits is not None else default
    searching = root.find("searching")
    book = searching.find("book-search") if searching is not None else None
    plain = searching.find("search") if searching is not None else None
    params = tuple((book.get("supportedParams") or "").split(",")) if book is not None else ()
    ids = tuple(sorted({int(item.get("id")) for item in root.iter() if item.tag in ("category", "subcat")
                        and (item.get("id") or "").isdigit()}))
    return Caps(limit_default=default, limit_max=maximum,
                book_search=book is not None and book.get("available") == "yes" and "title" in params
                and "author" in params,
                book_params=tuple(item for item in params if item),
                search=plain is None or plain.get("available", "yes") == "yes", categories=ids)


def _attributes(item: ElementTree.Element) -> dict[str, str]:
    found: dict[str, str] = {}
    for tag in (_NEWZNAB + "attr", _TORZNAB + "attr"):
        for attr in item.findall(tag):
            name, value = attr.get("name"), attr.get("value")
            if name and value is not None:
                found.setdefault(name, value)
    return found


def _int(value: str | None) -> int | None:
    return int(value) if value is not None and re.fullmatch(r"\d{1,18}", value.strip()) else None


def _when(text: str | None) -> datetime | None:
    try:
        moment = parsedate_to_datetime(text) if text else None
    except (TypeError, ValueError):
        return None
    return moment.astimezone(timezone.utc) if moment is not None and moment.tzinfo else moment


def parse_search(data: bytes, protocol: str) -> list[Candidate]:
    """The items of a search answer, in the order the indexer gave them. An item with no title or no link is skipped."""
    root = _read(data)
    _error_in(root)
    if root.tag != "rss":
        raise IndexerError("it did not send a feed the library can read")
    candidates: list[Candidate] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        attributes = _attributes(item)
        enclosure = item.find("enclosure")
        link = (attributes.get("magneturl") or (enclosure.get("url") if enclosure is not None else None)
                or item.findtext("link") or "").strip()
        if not title or not link:
            continue
        size = _int(attributes.get("size")) or (_int(enclosure.get("length")) if enclosure is not None else None)
        categories = tuple(dict.fromkeys(
            int(value) for value in [attr.get("value") for tag in (_NEWZNAB + "attr", _TORZNAB + "attr")
                                     for attr in item.findall(tag) if attr.get("name") == "category"]
            if value and value.isdigit()))
        ratio = attributes.get("minimumratio")
        try:
            minimum_ratio = float(ratio) if ratio is not None else None
        except ValueError:
            minimum_ratio = None
        candidates.append(Candidate(
            title=title, guid=(item.findtext("guid") or link).strip(), link=link, size=size, categories=categories,
            published=_when(item.findtext("pubDate")), protocol=protocol, seeders=_int(attributes.get("seeders")),
            peers=_int(attributes.get("peers")), infohash=(attributes.get("infohash") or "").lower() or None,
            password=_int(attributes.get("password")), grabs=_int(attributes.get("grabs")),
            minimum_ratio=minimum_ratio, minimum_seed_seconds=_int(attributes.get("minimumseedtime")),
            attributes=attributes))
    return candidates


# --- one indexer ----------------------------------------------------------------------------------------------------


class Pacer:
    """Keeps requests to one indexer at least ``gap`` seconds apart, across threads."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next: dict[int, float] = {}

    def wait(self, key: int, gap: float = MIN_GAP_SECONDS) -> None:
        with self._lock:
            now = self._clock()
            ready = self._next.get(key, 0.0)
            if now < ready:
                self._sleep(ready - now)
                now = ready
            self._next[key] = now + gap


PACER = Pacer()


def _key(session: Session, indexer: Indexer) -> str | None:
    """The key an indexer is called with: its own, or Prowlarr's for one read from Prowlarr."""
    if indexer.source == IndexerSource.PROWLARR.value:
        return settings.get(session, "prowlarr_api_key")
    return indexer.api_key


def endpoint(indexer: Indexer) -> str:
    """The address of the indexer's API: the stored base, with ``/api`` unless it already ends so."""
    base = indexer.url.rstrip("/")
    return base if base.endswith("/api") else base + "/api"


class Client:
    """The Newznab or Torznab API of one indexer, over an injectable transport."""

    def __init__(self, indexer: Indexer, key: str | None, transport: Transport = http.fetch,
                 pacer: Pacer | None = None) -> None:
        self.indexer, self._key, self._transport, self._pacer = indexer, key, transport, pacer or PACER
        self.base = endpoint(indexer)

    def _get(self, params: dict[str, Any]) -> bytes:
        query = {**params, **({"apikey": self._key} if self._key else {})}
        url = f"{self.base}?{urlencode(query, doseq=True)}"
        if not http.under(self.base, url):
            raise IndexerError("its address could not be used")
        self._pacer.wait(self.indexer.id or 0)
        response = self._transport("GET", url, {"Accept": "application/xml, text/xml, application/rss+xml"}, None)
        if response.status == 429 or response.status >= 500:
            raise IndexerError(f"it answered HTTP {response.status}")
        if response.status in (401, 403):
            raise IndexerError(f"it refused the credentials (HTTP {response.status})", IndexerError.AUTH)
        if response.status == 404:
            raise IndexerError("it has nothing at this address (HTTP 404); check the address")
        if response.status != 200:
            raise IndexerError(f"it answered HTTP {response.status}")
        return response.body

    def caps(self) -> Caps:
        return parse_caps(self._get({"t": "caps"}))

    def search(self, kind: MediaKind, title: str, author: str | None, caps: Caps | None = None,
               limit: int | None = None) -> list[Candidate]:
        """Candidates for a kind of media: a book search when advertised, else a free query; the kind's categories."""
        caps = caps or Caps()
        wanted = self.indexer.categories.get(kind.value) or []
        params: dict[str, Any] = {"extended": 1, "limit": min(limit or caps.limit_default, caps.limit_max)}
        if wanted:
            params["cat"] = ",".join(str(number) for number in wanted)
        if caps.book_search and author:
            params.update({"t": "book", "title": title, "author": author})
        else:
            params.update({"t": "search", "q": " ".join(part for part in (title, author) if part)})
        return parse_search(self._get(params), self.indexer.protocol)


# --- state: what a failure does -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Searched:
    """The answer of ``search_one``: candidates, or why there are none."""

    candidates: list[Candidate]
    skipped: str | None = None  # why this indexer was not asked: off, paused, or failed
    #: What the indexer said when it failed, without any address or key in it.
    error: str | None = None


def usable(indexer: Indexer, now: datetime, *, interactive: bool = False) -> str | None:
    """Why an indexer may not be asked now, or ``None`` when it may. A paused one returns by itself at ``next_try``."""
    if indexer.state == State.OFF.value:
        return "off"
    if not (indexer.interactive if interactive else indexer.automatic):
        return "not used for this kind of search"
    if indexer.state == State.PAUSED.value and indexer.next_try is not None and now < indexer.next_try:
        return "paused"
    return None


def succeeded(indexer: Indexer, now: datetime) -> None:
    """A good answer: the indexer works, and the next failure starts the backoff over."""
    indexer.state, indexer.reason_code, indexer.reason_details = State.ACTIVE.value, None, None
    indexer.backoff_step, indexer.next_try = 0, None
    indexer.updated_at = now


def failed(indexer: Indexer, error: IndexerError | Unreachable, now: datetime) -> None:
    """Put the indexer in the state a failure calls for: paused with the next backoff step, or switched off."""
    severity = error.severity if isinstance(error, IndexerError) else IndexerError.TRANSIENT
    indexer.updated_at = now
    if severity == IndexerError.AUTH:
        indexer.state, indexer.next_try = State.OFF.value, None
        indexer.reason_code = "connection_off_authentication_failed"
        indexer.reason_details = reasons.record(indexer.reason_code, reasons.Outcome.CONNECTION,
                                                {"connection": indexer.name})
    elif severity == IndexerError.SUSPENDED:
        indexer.state, indexer.next_try = State.OFF.value, None
        indexer.reason_code = "connection_off_suspended"
        indexer.reason_details = reasons.record(indexer.reason_code, reasons.Outcome.CONNECTION,
                                                {"connection": indexer.name})
    else:
        step = min(indexer.backoff_step, len(BACKOFF) - 1)
        wait = BACKOFF[step]
        indexer.state, indexer.backoff_step = State.PAUSED.value, indexer.backoff_step + 1
        indexer.next_try = now + wait
        indexer.reason_code = "connection_paused"
        indexer.reason_details = reasons.record(
            indexer.reason_code, reasons.Outcome.CONNECTION,
            {"connection": indexer.name, "backoff": int(wait.total_seconds()),
             "next_try": indexer.next_try.isoformat()})


def search_one(session: Session, indexer: Indexer, kind: MediaKind, title: str, author: str | None, *,
               now: datetime | None = None, interactive: bool = False, transport: Transport = http.fetch,
               pacer: Pacer | None = None, caps: Caps | None = None) -> Searched:
    """Search one indexer and keep its state in step with what happened. Never raises for an indexer's failure."""
    when = now or datetime.now(timezone.utc)
    skipped = usable(indexer, when, interactive=interactive)
    if skipped is not None:
        return Searched([], skipped)
    client = Client(indexer, _key(session, indexer), transport, pacer)
    try:
        found = caps or client.caps()
        candidates = client.search(kind, title, author, found)
    except (IndexerError, Unreachable) as error:
        failed(indexer, error, when)
        session.flush()
        return Searched([], "failed", str(error))
    succeeded(indexer, when)
    session.flush()
    return Searched(candidates)


def search_all(session: Session, kind: MediaKind, title: str, author: str | None, *, now: datetime | None = None,
               interactive: bool = False, transport: Transport = http.fetch, pacer: Pacer | None = None
               ) -> list[tuple[Indexer, Searched]]:
    """Ask every indexer that may be asked, lowest priority number first, and say what each one answered."""
    found = []
    for indexer in session.scalars(select(Indexer).order_by(Indexer.priority, Indexer.name)):
        found.append((indexer, search_one(session, indexer, kind, title, author, now=now, interactive=interactive,
                                          transport=transport, pacer=pacer)))
    return found


def test_indexer(session: Session, indexer: Indexer, *, transport: Transport = http.fetch, pacer: Pacer | None = None):
    """The connection test (spec 4.6): its capabilities answer and it has a category for each kind it is asked for."""
    from .connections import TestResult

    client = Client(indexer, _key(session, indexer), transport, pacer)
    try:
        caps = client.caps()
    except (IndexerError, Unreachable) as error:
        codes = {IndexerError.AUTH: "connection_off_authentication_failed",
                 IndexerError.SUSPENDED: "connection_off_suspended"}
        code = codes.get(getattr(error, "severity", ""), "connection_off_failed_test_on_save")
        details = {"connection": indexer.name}
        if code == "connection_off_failed_test_on_save":
            details["error"] = str(error)
        return TestResult(False, code, details)
    warnings = []
    for kind in MediaKind:
        wanted = indexer.categories.get(kind.value) or []
        if caps.categories and wanted and not any(number in caps.categories for number in wanted):
            warnings.append(f"It lists none of the categories {', '.join(map(str, wanted))} for {kind.label.lower()}.")
    if not caps.book_search:
        warnings.append("It does not advertise a book search, so the library searches with a free query.")
    return TestResult(True, warnings=tuple(warnings))


# --- Prowlarr -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Refreshed:
    added: int = 0
    updated: int = 0
    gone: int = 0
    error: str | None = None
    skipped: bool = False


def prowlarr_get(session: Session, path: str, transport: Transport = http.fetch) -> Any:
    """GET a path of Prowlarr's API and give back the JSON. ``IndexerError``/``Unreachable`` say what went wrong."""
    base = (settings.get(session, "prowlarr_url") or "").rstrip("/")
    key = settings.get(session, "prowlarr_api_key")
    if not base:
        raise IndexerError("Prowlarr's address is not set")
    if not key:
        raise IndexerError("Prowlarr's API key is not set")
    url = f"{base}{path}"
    if not http.under(base, url):
        raise IndexerError("its address could not be used")
    response = transport("GET", url, {"X-Api-Key": key, "Accept": "application/json"}, None)
    if response.status in (401, 403):
        raise IndexerError("Prowlarr refused the API key", IndexerError.AUTH)
    if response.status != 200:
        raise IndexerError(f"Prowlarr answered HTTP {response.status}")
    try:
        return json.loads(response.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise IndexerError("Prowlarr sent something that is not JSON") from None


def refresh_from_prowlarr(session: Session, *, now: datetime | None = None,
                          transport: Transport = http.fetch) -> Refreshed:
    """Read Prowlarr's indexers: add new ones, update changed ones, switch off and mark any it no longer lists.

    Nothing is deleted. An indexer Prowlarr has switched off is treated as not listed. If Prowlarr cannot be read, no
    indexer is touched (a failed read is not "they are all gone"). Not configured: nothing happens.
    """
    when = now or datetime.now(timezone.utc)
    base = (settings.get(session, "prowlarr_url") or "").rstrip("/")
    if not base or not settings.get(session, "prowlarr_api_key"):
        return Refreshed(skipped=True)
    try:
        listed = prowlarr_get(session, "/api/v1/indexer", transport)
    except (IndexerError, Unreachable) as error:
        return Refreshed(error=str(error))
    if not isinstance(listed, list):
        return Refreshed(error="Prowlarr sent a list the library cannot read")
    existing = {item.prowlarr_id: item for item in session.scalars(
        select(Indexer).where(Indexer.source == IndexerSource.PROWLARR.value))}
    names = {item.name for item in session.scalars(select(Indexer))}
    added = updated = 0
    seen: set[int] = set()
    for entry in listed:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), int) or not entry.get("enable", True):
            continue
        protocol = entry.get("protocol")
        if protocol not in ("usenet", "torrent"):
            continue
        seen.add(entry["id"])
        name = (str(entry.get("name") or f"Prowlarr {entry['id']}")).strip()[:100]
        url = f"{base}/{entry['id']}"
        current = existing.get(entry["id"])
        if current is None:
            if name in names:
                name = f"{name} (Prowlarr {entry['id']})"[:100]
            names.add(name)
            session.add(Indexer(
                name=name, protocol=protocol, url=url, api_key=None, source=IndexerSource.PROWLARR.value,
                prowlarr_id=entry["id"], automatic=True, interactive=True,
                priority=_priority(entry.get("priority")), categories={"book": [7020], "audiobook": [3030]},
                state=State.UNTESTED.value, backoff_step=0, gone_from_prowlarr=False, created_at=when,
                updated_at=when))
            added += 1
            continue
        changed = (current.url, current.protocol) != (url, protocol) or current.gone_from_prowlarr
        current.url, current.protocol = url, protocol
        if current.gone_from_prowlarr:  # it is back: a person's earlier choice to switch it off is not remembered here
            current.gone_from_prowlarr = False
            current.state, current.reason_code, current.reason_details = State.UNTESTED.value, None, None
            current.backoff_step, current.next_try = 0, None
        if changed:
            current.updated_at = when
            updated += 1
    gone = 0
    for prowlarr_id, current in existing.items():
        if prowlarr_id not in seen and not current.gone_from_prowlarr:
            current.gone_from_prowlarr, current.state = True, State.OFF.value
            current.reason_code = "connection_off_gone_from_prowlarr"
            current.reason_details = reasons.record(current.reason_code, reasons.Outcome.CONNECTION,
                                                    {"connection": current.name})
            current.updated_at = when
            gone += 1
    session.flush()
    return Refreshed(added, updated, gone)


#: The Prowlarr list is read once a day by the worker (spec 4.6); a failed read is tried again after an hour.
REFRESH_EVERY = timedelta(days=1)
RETRY_AFTER = timedelta(hours=1)
READER = Actor.library("prowlarr")


def refresh_due(session: Session, wall: datetime) -> bool:
    """Whether the daily read of Prowlarr's list is due: it is set up and a day has passed since the last one."""
    if not (settings.get(session, "prowlarr_url") and settings.get(session, "prowlarr_api_key")):
        return False
    last = session.scalar(select(func.max(Activity.started_at)).where(
        Activity.kind == ActivityKind.PROWLARR_READ.value, Activity.outcome == ActivityOutcome.SUCCEEDED.value))
    return last is None or wall - last.astimezone(timezone.utc) >= REFRESH_EVERY


def read_prowlarr(session: Session, actor: Actor = READER, *, through: Through = Through.BACKGROUND,
                  now: datetime | None = None, transport: Transport = http.fetch) -> Refreshed:
    """Read Prowlarr's list and record that it was read (who, when, and what changed). A read that failed is not
    recorded (it would be one a day or one an hour for as long as Prowlarr is down); the caller says so, and the worker
    tries again in an hour."""
    when = now or datetime.now(timezone.utc)
    done = refresh_from_prowlarr(session, now=when, transport=transport)
    if done.skipped or done.error:
        return done
    recording.record(
        session, ActivityKind.PROWLARR_READ, actor, through=through, outcome=ActivityOutcome.SUCCEEDED, now=when,
        generated=[NewEntity(EntityKind.SETTING, subject_id="prowlarr",
                             attributes={"setting": "prowlarr indexers", "added": done.added,
                                         "updated": done.updated, "gone": done.gone})])
    return done


def _priority(value: Any) -> int:
    """Prowlarr's priority (1 highest, 50 default) as ours (the lowest is tried first): the same scale."""
    return value if isinstance(value, int) and 1 <= value <= 50 else 25


def register() -> None:
    """Make the indexer connection test the one the connections service runs."""
    from . import connections

    connections.register_tester("indexer", lambda session, indexer: test_indexer(session, indexer))


__all__ = ["BACKOFF", "Caps", "Candidate", "Client", "IndexerError", "PACER", "Pacer", "Refreshed", "Searched",
           "endpoint", "failed", "parse_caps", "parse_search", "prowlarr_get", "read_prowlarr", "refresh_due",
           "refresh_from_prowlarr", "register",
           "search_all", "search_one", "succeeded", "test_indexer", "usable"]
