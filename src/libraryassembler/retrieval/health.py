"""The health of what retrieval talks to, in one list (spec 4.14, #205).

Every indexer, download client, Prowlarr and metadata provider with its state and, when it is not well, the reason in
words: an indexer that is paused (with the backoff step and next try), switched off (refused credentials, suspended,
gone from Prowlarr, by an admin, a failed test), a client that is unreachable or whose completed folder is not, a
provider that is switched off. The Health page and the API both read it, so they cannot disagree. No secret is ever in
it.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from .. import reasons
from ..notifications import service as notifications
from ..settings import service as settings
from . import connections
from .models import State


@dataclass(frozen=True, slots=True)
class Connection:
    kind: str  # indexer, client, prowlarr or provider
    name: str
    ok: bool
    state: str  # working, not tried, paused, off
    reason_code: str | None = None
    reason: str | None = None
    detail: str | None = None


_STATES = {State.ACTIVE.value: "working", State.UNTESTED.value: "not tried yet", State.PAUSED.value: "paused",
           State.OFF.value: "off"}


def _of(kind: str, item, extra: str | None = None) -> Connection:
    off = (not item.enabled) if hasattr(item, "enabled") and not item.enabled else item.state == State.OFF.value
    state = "off" if off else _STATES[item.state]
    why = reasons.sentence(item.reason_code, item.reason_details or {}) if item.reason_code else None
    return Connection(kind, item.name, state in ("working", "not tried yet"), state, item.reason_code, why, extra)


def connections_of(session: Session) -> list[Connection]:
    """Everything retrieval depends on, indexers first (lowest priority number first), then clients, Prowlarr, the
    metadata providers and the notification targets."""
    found = [_of("indexer", item, f"{item.protocol}, from Prowlarr" if item.source == "prowlarr" else item.protocol)
             for item in connections.indexers(session)]
    found += [_of("client", item, "SABnzbd" if item.type == "sabnzbd" else "qBittorrent")
              for item in connections.clients(session)]
    if settings.get(session, "prowlarr_url"):
        has_key = bool(settings.get(session, "prowlarr_api_key"))
        found.append(Connection("prowlarr", "Prowlarr", has_key, "working" if has_key else "off",
                                None if has_key else "connection_off_authentication_failed",
                                None if has_key else "Prowlarr's address is set but its API key is not."))
    for key, name in (("open_library_enabled", "Open Library"), ("audnexus_enabled", "Audnexus")):
        on = bool(settings.get(session, key))
        found.append(Connection("provider", name, True, "working" if on else "off", None,
                                None if on else f"{name} is switched off (Settings, Metadata)."))
    found += [Connection("notification", item.name, item.ok, item.state, item.reason_code, item.reason, item.detail)
              for item in notifications.health(session)]
    return found


def problems(session: Session) -> int:
    """How many connections are not well: for the home page's count."""
    return sum(1 for item in connections_of(session) if not item.ok and item.kind != "provider")


__all__ = ["Connection", "connections_of", "problems"]
