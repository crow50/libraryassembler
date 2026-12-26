"""Indexers, download clients and path mappings: adding, changing, switching off and removing them (spec 4.6, #199).

Admins only (these are household settings, spec 4.15: admin writes are UI-only). Every change is recorded on the
spine as a ``settings_change`` of a setting named ``indexer:3`` or ``client:2``: who, when, the old and new values of
what is not a secret, and for a key or password only that it changed, never the value (ADR 0006). A save is checked
first and refuses before it writes.

**A connection is saved even when its test cannot run yet.** The tests belong to the adapters (the indexer and client
tickets); they register a function with ``register_tester`` and until one does, a new connection is ``untested`` and
says so. When a tester says it fails, the connection is still saved, switched off, with the reason (spec 4.6).

An indexer read from Prowlarr is never deleted: it is switched off and marked when Prowlarr no longer lists it.
A client cannot be removed while it has grabs in progress; the refusal lists them (``grabs_in_progress``, which the
grab ticket fills in).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library.kinds import MediaKind
from ..members.roles import Area, require
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import indexers as indexers_module
from .models import (BlocklistEntry, ClientType, DownloadClient, Grab, GrabState, Indexer, IndexerSource,
                     PathMapping, Protocol, Release, State)

#: What a field left out of a change means: leave it as it is. (``None`` is a value: an empty seed goal.)
UNSET: Any = object()
#: The categories searched for each kind unless an admin says otherwise (spec 4.6: 7020 ebooks, 3030 audiobooks).
DEFAULT_CATEGORIES = {MediaKind.BOOK.value: [7020], MediaKind.AUDIOBOOK.value: [3030]}
DEFAULT_CATEGORY = "libraryassembler"
#: Fields of an indexer or client that are secrets: recorded as "changed" and never as a value.
SECRET_FIELDS = frozenset({"api_key", "password"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- tests (the adapters register theirs) ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TestResult:
    """What a connection test found. ``ok`` is True or False; ``code`` and ``details`` are the reason when it is not,
    from the closed list (``connection_off_failed_test_on_save``, ``connection_client_unreachable``...)."""

    __test__ = False  # not a test class, whatever pytest thinks of the name

    ok: bool
    code: str | None = None
    details: Mapping[str, Any] | None = None
    #: Things worth knowing that do not fail it, such as "torrents would be copied rather than hardlinked".
    warnings: tuple[str, ...] = ()


#: ``kind`` ("indexer", "sabnzbd", "qbittorrent") to a function that tries the connection.
Tester = Callable[[Session, Any], TestResult]
TESTERS: dict[str, Tester] = {}


def register_tester(kind: str, tester: Tester) -> None:
    TESTERS[kind] = tester


def tested(kind: str) -> bool:
    return kind in TESTERS


def _apply_test(session: Session, connection: Indexer | DownloadClient, kind: str) -> TestResult | None:
    """Run the test for a connection, if there is one, and put the connection in the state it found."""
    tester = TESTERS.get(kind)
    if tester is None:
        return None
    result = tester(session, connection)
    if result.ok:
        connection.state = State.ACTIVE.value
        connection.reason_code, connection.reason_details = None, None
    else:
        connection.state = State.OFF.value
        code = result.code or "connection_off_failed_test_on_save"
        connection.reason_code = code
        connection.reason_details = reasons.record(code, reasons.Outcome.CONNECTION, dict(result.details or {}))
    return result


def test(session: Session, acting: Acting, kind: str, connection_id: int) -> TestResult | None:
    """Try a saved connection again (the page's Test button). ``None`` when its adapter is not built yet."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    connection = get_indexer(session, connection_id) if kind == "indexer" else get_client(session, connection_id)
    if connection is None:
        raise Refusal("connection_not_found", {"what": kind})
    result = _apply_test(session, connection, kind if kind == "indexer" else connection.type)
    if result is not None:
        connection.updated_at = _now()
        session.flush()
    return result


# --- checking what was typed ----------------------------------------------------------------------------------------


def _invalid(what: str, problem: str) -> Refusal:
    return Refusal("connection_invalid", {"what": what, "problem": problem})


def clean_name(name: str | None, what: str = "name") -> str:
    text = re.sub(r"\s+", " ", name or "").strip()
    if not text:
        raise _invalid(what, "cannot be empty")
    if len(text) > 100:
        raise _invalid(what, "cannot be longer than 100 characters")
    return text


def clean_url(url: str | None, what: str = "address") -> str:
    """An http or https address with a host, no login in it, no query and no fragment, without a trailing slash."""
    text = (url or "").strip()
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise _invalid(what, "is not an address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise _invalid(what, "must start with http:// or https:// and name a host")
    if parts.username or parts.password:
        raise _invalid(what, "must not hold a login; put the key or password in its own field")
    if parts.query or parts.fragment:
        raise _invalid(what, "must not have a query or a fragment; the key goes in its own field")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}{f':{port}' if port else ''}{parts.path.rstrip('/')}"


def clean_priority(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise _invalid("priority", "must be a whole number from 1 to 50") from None
    if not 1 <= number <= 50:
        raise _invalid("priority", "must be from 1 to 50 (the lowest is tried first)")
    return number


def clean_categories(book: str | Sequence[int] | None, audiobook: str | Sequence[int] | None) -> dict[str, list[int]]:
    """The categories to search per kind, from text such as "7020, 7000" or from numbers."""
    found: dict[str, list[int]] = {}
    for kind, raw, default in ((MediaKind.BOOK.value, book, [7020]), (MediaKind.AUDIOBOOK.value, audiobook, [3030])):
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            found[kind] = list(default)
            continue
        items = re.split(r"[,\s]+", raw.strip()) if isinstance(raw, str) else [str(item) for item in raw]
        numbers: list[int] = []
        for item in items:
            if not item:
                continue
            if not item.isdigit() or not 1000 <= int(item) <= 99999:
                raise _invalid(f"{kind} categories", "must be Newznab category numbers such as 7020")
            if int(item) not in numbers:
                numbers.append(int(item))
        found[kind] = numbers or list(default)
    return found


def _seed_goal(ratio: Any, days: Any) -> tuple[float | None, int | None]:
    try:
        r = None if ratio in (None, "") else float(ratio)
        d = None if days in (None, "") else int(days)
    except (TypeError, ValueError):
        raise _invalid("seed goal", "must be numbers") from None
    if (r is not None and not 0 <= r <= 100) or (d is not None and not 0 <= d <= 3650):
        raise _invalid("seed goal", "is out of range")
    return r, d


def _secret(value: Any) -> str | None:
    text = str(value).strip() if value not in (None, UNSET) else ""
    return text or None


def _name_free(session: Session, model: type[Indexer] | type[DownloadClient], name: str,
               own: int | None = None) -> None:
    other = session.scalar(select(model).where(model.name == name))
    if other is not None and other.id != own:
        raise Refusal("connection_name_taken", {"name": name})


# --- recording ------------------------------------------------------------------------------------------------------


def _visible(connection: Indexer | DownloadClient) -> dict[str, Any]:
    """What History may show of a connection: every column but the secrets."""
    columns = {"name", "protocol", "url", "source", "automatic", "interactive", "priority", "categories", "seed_ratio",
               "seed_days", "type", "category", "enabled", "state", "username"}
    return {name: getattr(connection, name) for name in columns if hasattr(connection, name)}


def _record(session: Session, acting: Acting, subject: str, old: dict[str, Any] | None, new: dict[str, Any] | None,
            secrets_changed: bool, now: datetime) -> None:
    """One ``settings_change`` for a connection. A secret's change is only that it changed (ADR 0006)."""
    changed = {key: value for key, value in (new or {}).items() if (old or {}).get(key) != value}
    attributes: dict[str, Any] = {"setting": subject, "old": {key: (old or {}).get(key) for key in changed},
                                  "new": changed, "login_changed": secrets_changed}
    recording.record(session, ActivityKind.SETTINGS_CHANGE, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED,
                     generated=[NewEntity(EntityKind.SETTING, subject_id=subject, attributes=attributes)], now=now)


# --- indexers -------------------------------------------------------------------------------------------------------


def indexers(session: Session) -> list[Indexer]:
    return list(session.scalars(select(Indexer).order_by(Indexer.priority, Indexer.name)))


def get_indexer(session: Session, indexer_id: int) -> Indexer:
    found = session.get(Indexer, indexer_id)
    if found is None:
        raise Refusal("connection_not_found", {"what": f"Indexer {indexer_id}"})
    return found


def _protocol(value: str) -> str:
    try:
        return Protocol(str(value).strip().lower()).value
    except ValueError:
        raise _invalid("protocol", "must be usenet or torrent") from None


def add_indexer(session: Session, acting: Acting, *, name: str, protocol: str, url: str, api_key: str | None = None,
                priority: Any = 25, automatic: bool = True, interactive: bool = True,
                book_categories: str | Sequence[int] | None = None,
                audiobook_categories: str | Sequence[int] | None = None, seed_ratio: Any = None,
                seed_days: Any = None, source: str = IndexerSource.HAND.value,
                prowlarr_id: int | None = None) -> Indexer:
    """Add an indexer by hand (a generic Newznab or Torznab endpoint). Refuses before it writes."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    clean = clean_name(name)
    _name_free(session, Indexer, clean)
    chosen = _protocol(protocol)
    ratio, days = _seed_goal(seed_ratio, seed_days)
    now = _now()
    indexer = Indexer(name=clean, protocol=chosen, url=clean_url(url), api_key=_secret(api_key), source=source,
                      prowlarr_id=prowlarr_id, automatic=bool(automatic), interactive=bool(interactive),
                      priority=clean_priority(priority),
                      categories=clean_categories(book_categories, audiobook_categories),
                      seed_ratio=ratio if chosen == Protocol.TORRENT.value else None,
                      seed_days=days if chosen == Protocol.TORRENT.value else None,
                      state=State.UNTESTED.value, backoff_step=0, gone_from_prowlarr=False, created_at=now,
                      updated_at=now)
    session.add(indexer)
    session.flush()
    _apply_test(session, indexer, "indexer")
    session.flush()
    _record(session, acting, f"indexer:{indexer.id}", None, _visible(indexer), bool(indexer.api_key), now)
    return indexer


def edit_indexer(session: Session, acting: Acting, indexer_id: int, *, name: Any = UNSET, url: Any = UNSET,
                 api_key: Any = UNSET, clear_api_key: bool = False, priority: Any = UNSET, automatic: Any = UNSET,
                 interactive: Any = UNSET, book_categories: Any = UNSET, audiobook_categories: Any = UNSET,
                 seed_ratio: Any = UNSET, seed_days: Any = UNSET) -> Indexer:
    """Change an indexer. A field left out is left alone; a key left blank is kept; every value is checked first."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    indexer = get_indexer(session, indexer_id)
    before = _visible(indexer)
    new_name = clean_name(name) if name is not UNSET else indexer.name
    _name_free(session, Indexer, new_name, indexer.id)
    new_url = clean_url(url) if url is not UNSET else indexer.url
    new_priority = clean_priority(priority) if priority is not UNSET else indexer.priority
    categories = indexer.categories
    if book_categories is not UNSET or audiobook_categories is not UNSET:
        categories = clean_categories(
            indexer.categories["book"] if book_categories is UNSET else book_categories,
            indexer.categories["audiobook"] if audiobook_categories is UNSET else audiobook_categories)
    ratio, days = indexer.seed_ratio, indexer.seed_days
    if seed_ratio is not UNSET or seed_days is not UNSET:
        ratio, days = _seed_goal(indexer.seed_ratio if seed_ratio is UNSET else seed_ratio,
                                 indexer.seed_days if seed_days is UNSET else seed_days)
    indexer.name, indexer.url, indexer.priority, indexer.categories = new_name, new_url, new_priority, categories
    if indexer.protocol == Protocol.TORRENT.value:
        indexer.seed_ratio, indexer.seed_days = ratio, days
    if automatic is not UNSET:
        indexer.automatic = bool(automatic)
    if interactive is not UNSET:
        indexer.interactive = bool(interactive)
    secret_changed = False
    if clear_api_key and indexer.api_key:
        indexer.api_key, secret_changed = None, True
    elif _secret(api_key):
        indexer.api_key, secret_changed = _secret(api_key), True
    now = _now()
    needs_test = secret_changed or new_url != before["url"]
    if needs_test:
        _apply_test(session, indexer, "indexer")
    indexer.updated_at = now
    session.flush()
    if _visible(indexer) != before or secret_changed:
        _record(session, acting, f"indexer:{indexer.id}", before, _visible(indexer), secret_changed, now)
    return indexer


def set_indexer_enabled(session: Session, acting: Acting, indexer_id: int, enabled: bool) -> Indexer:
    """Switch an indexer on or off by hand. Off is a state with a reason; on tries the connection again (when its
    adapter exists) or leaves it ``untested``. An indexer Prowlarr no longer lists cannot be switched on."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    indexer = get_indexer(session, indexer_id)
    before = _visible(indexer)
    if enabled and indexer.gone_from_prowlarr:
        raise Refusal("connection_gone", {"name": indexer.name})
    if enabled:
        indexer.state, indexer.reason_code, indexer.reason_details = State.UNTESTED.value, None, None
        indexer.backoff_step, indexer.next_try = 0, None
        _apply_test(session, indexer, "indexer")
    else:
        indexer.state = State.OFF.value
        indexer.reason_code = "connection_off_by_admin"
        indexer.reason_details = reasons.record("connection_off_by_admin", reasons.Outcome.CONNECTION,
                                                {"connection": indexer.name})
        indexer.next_try = None
    indexer.updated_at = _now()
    session.flush()
    if _visible(indexer) != before:
        _record(session, acting, f"indexer:{indexer.id}", before, _visible(indexer), False, indexer.updated_at)
    return indexer


def remove_indexer(session: Session, acting: Acting, indexer_id: int) -> None:
    """Remove an indexer added by hand. One read from Prowlarr is switched off instead (spec 4.6: never deleted)."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    indexer = get_indexer(session, indexer_id)
    if indexer.source == IndexerSource.PROWLARR.value:
        raise Refusal("connection_from_prowlarr", {"name": indexer.name})
    if session.scalar(select(Release.id).where(Release.indexer_id == indexer.id).limit(1)) is not None or \
            session.scalar(select(BlocklistEntry.id).where(BlocklistEntry.indexer_id == indexer.id).limit(1)):
        raise Refusal("connection_has_history", {"name": indexer.name})
    before = _visible(indexer)
    subject = f"indexer:{indexer.id}"
    session.delete(indexer)
    session.flush()
    _record(session, acting, subject, before, {"removed": True}, False, _now())


# --- download clients -----------------------------------------------------------------------------------------------


def clients(session: Session) -> list[DownloadClient]:
    return list(session.scalars(select(DownloadClient).order_by(DownloadClient.priority, DownloadClient.name)))


def get_client(session: Session, client_id: int) -> DownloadClient:
    found = session.get(DownloadClient, client_id)
    if found is None:
        raise Refusal("connection_not_found", {"what": f"Download client {client_id}"})
    return found


def _client_type(value: str) -> str:
    try:
        return ClientType(str(value).strip().lower()).value
    except ValueError:
        raise _invalid("type", "must be sabnzbd or qbittorrent") from None


def _category(value: str | None) -> str:
    text = (value or "").strip() or DEFAULT_CATEGORY
    if not re.fullmatch(r"[A-Za-z0-9 _.-]{1,100}", text):
        raise _invalid("category", "may hold letters, digits, spaces and . _ - only")
    return text


def add_client(session: Session, acting: Acting, *, name: str, type: str,  # noqa: A002
               url: str, api_key: str | None = None, username: str | None = None, password: str | None = None,
               category: str | None = None, priority: Any = 25) -> DownloadClient:
    """Add a download client. Refuses before it writes."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    clean = clean_name(name)
    _name_free(session, DownloadClient, clean)
    kind = _client_type(type)
    now = _now()
    client = DownloadClient(name=clean, type=kind, url=clean_url(url), api_key=_secret(api_key),
                            username=(username or "").strip() or None, password=_secret(password),
                            category=_category(category), priority=clean_priority(priority), enabled=True,
                            state=State.UNTESTED.value, created_at=now, updated_at=now)
    session.add(client)
    session.flush()
    _apply_test(session, client, kind)
    session.flush()
    has_login = bool(client.api_key or client.password)
    _record(session, acting, f"client:{client.id}", None, _visible(client), has_login, now)
    return client


def edit_client(session: Session, acting: Acting, client_id: int, *, name: Any = UNSET, url: Any = UNSET,
                api_key: Any = UNSET, clear_api_key: bool = False, username: Any = UNSET, password: Any = UNSET,
                clear_password: bool = False, category: Any = UNSET, priority: Any = UNSET) -> DownloadClient:
    """Change a client. A field left out is left alone and a key or password left blank is kept."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    client = get_client(session, client_id)
    before = _visible(client)
    new_name = clean_name(name) if name is not UNSET else client.name
    _name_free(session, DownloadClient, new_name, client.id)
    new_url = clean_url(url) if url is not UNSET else client.url
    new_category = _category(category) if category is not UNSET else client.category
    new_priority = clean_priority(priority) if priority is not UNSET else client.priority
    client.name, client.url, client.category, client.priority = new_name, new_url, new_category, new_priority
    if username is not UNSET:
        client.username = (username or "").strip() or None
    secret_changed = False
    if clear_api_key and client.api_key:
        client.api_key, secret_changed = None, True
    elif _secret(api_key):
        client.api_key, secret_changed = _secret(api_key), True
    if clear_password and client.password:
        client.password, secret_changed = None, True
    elif _secret(password):
        client.password, secret_changed = _secret(password), True
    now = _now()
    if secret_changed or new_url != before["url"] or client.username != before["username"]:
        _apply_test(session, client, client.type)
    client.updated_at = now
    session.flush()
    if _visible(client) != before or secret_changed:
        _record(session, acting, f"client:{client.id}", before, _visible(client), secret_changed, now)
    return client


def set_client_enabled(session: Session, acting: Acting, client_id: int, enabled: bool) -> DownloadClient:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    client = get_client(session, client_id)
    before = _visible(client)
    client.enabled = bool(enabled)
    if enabled:
        client.state, client.reason_code, client.reason_details = State.UNTESTED.value, None, None
        _apply_test(session, client, client.type)
    else:
        client.state = State.OFF.value
        client.reason_code = "connection_off_by_admin"
        client.reason_details = reasons.record("connection_off_by_admin", reasons.Outcome.CONNECTION,
                                               {"connection": client.name})
    client.updated_at = _now()
    session.flush()
    if _visible(client) != before:
        _record(session, acting, f"client:{client.id}", before, _visible(client), False, client.updated_at)
    return client


def grabs_in_progress(session: Session, client: DownloadClient) -> list[str]:
    """What the client is still downloading, as words for the refusal: a grab that has not finished."""
    active = [state.value for state in GrabState if state.live]
    titles = session.scalars(select(Release.title).join(Grab, Grab.release_id == Release.id)
                             .where(Grab.client_id == client.id, Grab.state.in_(active)).order_by(Grab.id))
    return [f"“{title[:60]}”" for title in titles]


def remove_client(session: Session, acting: Acting, client_id: int) -> None:
    """Remove a client and its path mappings. Refused while it has grabs in progress, naming them."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    client = get_client(session, client_id)
    busy = grabs_in_progress(session, client)
    if busy:
        raise Refusal("client_in_use", {"name": client.name, "grabs": busy})
    if session.scalar(select(Grab.id).where(Grab.client_id == client.id).limit(1)) is not None:
        raise Refusal("connection_has_history", {"name": client.name})
    before = _visible(client)
    subject = f"client:{client.id}"
    for mapping in list(client.mappings):
        session.delete(mapping)
    session.delete(client)
    session.flush()
    _record(session, acting, subject, before, {"removed": True}, False, _now())


# --- path mappings --------------------------------------------------------------------------------------------------


def _absolute(path: str | None, what: str) -> str:
    text = (path or "").strip()
    if not text.startswith("/") and not re.match(r"^[A-Za-z]:[\\/]", text):
        raise _invalid(what, "must be a full path, such as /downloads/complete")
    if len(text) > 1 and text.endswith(("/", "\\")):
        text = text[:-1]
    return text


def add_mapping(session: Session, acting: Acting, client_id: int, client_path: str, library_path: str) -> PathMapping:
    """Map the folder a client reports to the folder the library sees it at (a prefix pair)."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    client = get_client(session, client_id)
    mapping = PathMapping(client_id=client.id, client_path=_absolute(client_path, "the client's path"),
                          library_path=_absolute(library_path, "the library's path"))
    if session.scalar(select(PathMapping.id).where(PathMapping.client_id == client.id,
                                                   PathMapping.client_path == mapping.client_path)) is not None:
        raise _invalid("the client's path", "already has a mapping")
    session.add(mapping)
    session.flush()
    session.refresh(client)
    recording.record(
        session, ActivityKind.SETTINGS_CHANGE, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.SETTING, subject_id=f"client:{client.id}",
                             attributes={"setting": f"client:{client.id}", "old": {},
                                         "new": {"path_mapping_added": [mapping.client_path, mapping.library_path]},
                                         "login_changed": False})])
    return mapping


def remove_mapping(session: Session, acting: Acting, mapping_id: int) -> None:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    mapping = session.get(PathMapping, mapping_id)
    if mapping is None:
        raise Refusal("connection_not_found", {"what": f"Path mapping {mapping_id}"})
    client_id, pair = mapping.client_id, [mapping.client_path, mapping.library_path]
    session.delete(mapping)
    session.flush()
    recording.record(
        session, ActivityKind.SETTINGS_CHANGE, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.SETTING, subject_id=f"client:{client_id}",
                             attributes={"setting": f"client:{client_id}", "old": {"path_mapping": pair},
                                         "new": {"path_mapping_removed": pair}, "login_changed": False})])


def map_path(client: DownloadClient, path: str) -> str | None:
    """The library's path for a path the client reported: the longest matching prefix wins; ``None`` if none does."""
    best: PathMapping | None = None
    for mapping in client.mappings:
        prefix = mapping.client_path
        stem = prefix.rstrip("/\\")
        inside = path == prefix or path.startswith((stem + "/", stem + "\\"))
        if inside and (best is None or len(prefix) > len(best.client_path)):
            best = mapping
    if best is None:
        return None
    rest = path[len(best.client_path):].replace("\\", "/")
    return best.library_path.rstrip("/") + rest


# --- the setup checklist --------------------------------------------------------------------------------------------


def ready(session: Session) -> bool:
    """At least one enabled client and one indexer that is not switched off: what getting media needs (spec 5)."""
    client = any(item.enabled and item.state != State.OFF.value for item in clients(session))
    indexer = any(item.state != State.OFF.value for item in indexers(session))
    return client and indexer


def page(session: Session) -> dict[str, Any]:
    """What the Downloading page lists, with each connection's state in words, for the template to lay out."""
    def why(item: Indexer | DownloadClient) -> str | None:
        if item.reason_code:
            return reasons.sentence(item.reason_code, item.reason_details or {})
        return None

    return {"indexers": indexers(session), "clients": clients(session), "why": why,
            "protocols": [p.value for p in Protocol], "client_types": [t.value for t in ClientType],
            "tested": {"indexer": tested("indexer"), "sabnzbd": tested("sabnzbd"),
                       "qbittorrent": tested("qbittorrent")}}


def read_prowlarr(session: Session, acting: Acting) -> indexers_module.Refreshed:
    """Read Prowlarr's list of indexers now (the admin's button). Records that it was read, and what changed."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    return indexers_module.read_prowlarr(session, acting.actor, through=acting.through)


def states(connections: Iterable[Indexer | DownloadClient]) -> dict[str, int]:
    found: dict[str, int] = {}
    for item in connections:
        found[item.state] = found.get(item.state, 0) + 1
    return found


__all__ = ["DEFAULT_CATEGORIES", "SECRET_FIELDS", "TESTERS", "TestResult", "UNSET", "add_client", "add_indexer",
           "add_mapping", "clean_categories", "clean_name", "clean_url", "clients", "edit_client", "edit_indexer",
           "get_client", "get_indexer", "grabs_in_progress", "indexers", "map_path", "page", "read_prowlarr", "ready",
           "register_tester",
           "remove_client", "remove_indexer", "remove_mapping", "set_client_enabled", "set_indexer_enabled",
           "states", "test", "tested"]
