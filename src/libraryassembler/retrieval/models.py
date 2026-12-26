"""The connections retrieval uses: indexers, download clients and the path mappings between them and the library
(spec 3 and 4.6, #199).

An **indexer** answers searches over Newznab (Usenet) or Torznab (torrents); Prowlarr is the recommended way to have
them, and an indexer it lists is **read**, not pushed (its own endpoint is used). A **download client** (SABnzbd or
qBittorrent) takes what a grab hands it. A **path mapping** turns the folder a client reports into the folder the
library sees, by prefix. Keys and passwords are secrets: stored in plain text behind the data directory's permissions
(ADR 0006), never shown again, never recorded, never logged.

Nothing here is deleted behind a person's back: an indexer that is gone from Prowlarr is switched off and marked.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime


class Protocol(StrEnum):
    USENET = "usenet"
    TORRENT = "torrent"


class IndexerSource(StrEnum):
    PROWLARR = "prowlarr"  # read from Prowlarr's list
    HAND = "hand"  # a generic Newznab or Torznab endpoint added by an admin


class ClientType(StrEnum):
    SABNZBD = "sabnzbd"
    QBITTORRENT = "qbittorrent"

    @property
    def protocol(self) -> Protocol:
        return Protocol.USENET if self is ClientType.SABNZBD else Protocol.TORRENT


class State(StrEnum):
    """Where a connection is. ``untested`` is a connection that has not been tried yet (a test arrives with its
    adapter); ``paused`` returns by itself at ``next_try``; ``off`` waits for a person."""

    UNTESTED = "untested"
    ACTIVE = "active"
    PAUSED = "paused"
    OFF = "off"


class Indexer(Base):
    __tablename__ = "indexer"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    protocol: Mapped[str] = mapped_column(String(10))
    #: The indexer's own Newznab or Torznab endpoint (through Prowlarr, ``{prowlarr}/{id}/``).
    url: Mapped[str] = mapped_column(Text)
    #: A secret: never shown again, recorded or logged.
    api_key: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(10), default=IndexerSource.HAND.value)
    #: Prowlarr's id for it, for an indexer read from Prowlarr.
    prowlarr_id: Mapped[int | None] = mapped_column(Integer, index=True)
    #: Used by the library's own searches / offered to a person's interactive search.
    automatic: Mapped[bool] = mapped_column(Boolean, default=True)
    interactive: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Lower is tried first.
    priority: Mapped[int] = mapped_column(Integer, default=25)
    #: ``{"book": [7020], "audiobook": [3030]}``: the categories to search for each kind.
    categories: Mapped[dict[str, Any]] = mapped_column(JSON)
    #: Seed-goal override for a torrent indexer; empty means the household's.
    seed_ratio: Mapped[float | None] = mapped_column(Float)
    seed_days: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(10), default=State.UNTESTED.value)
    #: Why it is paused or off: a code from the closed list and its details (spec section 7).
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: Backoff for a pause: which step it is on and when it may be tried again.
    backoff_step: Mapped[int] = mapped_column(Integer, default=0)
    next_try: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: Prowlarr no longer lists it: switched off and marked, never deleted.
    gone_from_prowlarr: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class DownloadClient(Base):
    __tablename__ = "download_client"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    type: Mapped[str] = mapped_column(String(12))
    url: Mapped[str] = mapped_column(Text)
    #: SABnzbd's key, or qBittorrent's (where the version has one). Secrets.
    api_key: Mapped[str | None] = mapped_column(Text)
    username: Mapped[str | None] = mapped_column(String(200))
    password: Mapped[str | None] = mapped_column(Text)
    #: The one category the library's downloads go in.
    category: Mapped[str] = mapped_column(String(100), default="libraryassembler")
    #: Lower is tried first: a grab goes to the highest-priority working client for its protocol.
    priority: Mapped[int] = mapped_column(Integer, default=25)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    state: Mapped[str] = mapped_column(String(10), default=State.UNTESTED.value)
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)

    mappings: Mapped[list["PathMapping"]] = relationship(back_populates="client", order_by="PathMapping.id")

    @property
    def protocol(self) -> Protocol:
        return ClientType(self.type).protocol


class PathMapping(Base):
    """A (client path, library path) prefix pair for one client (spec 4.6)."""

    __tablename__ = "path_mapping"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("download_client.id"), index=True)
    client_path: Mapped[str] = mapped_column(Text)
    library_path: Mapped[str] = mapped_column(Text)

    client: Mapped[DownloadClient] = relationship(back_populates="mappings")


__all__ = ["ClientType", "DownloadClient", "Indexer", "IndexerSource", "PathMapping", "Protocol", "State"]
