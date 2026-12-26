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

from sqlalchemy import JSON, BigInteger, Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime
from ..library.models import Media  # noqa: F401  (the relationship of a grab names it)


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


class Release(Base):
    """A snapshot of an indexer's candidate when it was seen (spec 3): what the indexer said, kept as it was."""

    __tablename__ = "release"
    __table_args__ = (UniqueConstraint("indexer_id", "guid", name="uq_release_indexer_id_guid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    indexer_id: Mapped[int] = mapped_column(ForeignKey("indexer.id"), index=True)
    guid: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    #: The link a client is handed. It may hold the indexer's key, so it is never shown or recorded.
    link: Mapped[str] = mapped_column(Text)
    protocol: Mapped[str] = mapped_column(String(10))
    size: Mapped[int | None] = mapped_column(BigInteger)
    categories: Mapped[list[int]] = mapped_column(JSON)
    published: Mapped[datetime | None] = mapped_column(UTCDateTime)
    seeders: Mapped[int | None] = mapped_column(Integer)
    peers: Mapped[int | None] = mapped_column(Integer)
    infohash: Mapped[str | None] = mapped_column(String(64))
    password: Mapped[int | None] = mapped_column(Integer)
    #: The indexer's own seed goal for a torrent, when it gave one.
    minimum_ratio: Mapped[float | None] = mapped_column(Float)
    minimum_seed_seconds: Mapped[int | None] = mapped_column(Integer)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)


class GrabState(StrEnum):
    """Where a grab is (spec 4.6). One record per attempt."""

    GRABBED = "grabbed"  # handed to a client
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"  # finished: its files were taken into ingestion, which settles whether a copy results
    IMPORTED = "imported"  # a copy of the media is held (a torrent goes on seeding, a Usenet job is cleared)
    SEEDING = "seeding"  # a torrent that was imported and is seeding until its goal is met
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"  # a person stopped it: removed from the client, not blocklisted

    @property
    def active(self) -> bool:
        """Holds one of the concurrent places (spec 6: at most 3 at once)."""
        return self in (GrabState.GRABBED, GrabState.DOWNLOADING)

    @property
    def live(self) -> bool:
        """Still has something to ask a client about."""
        return self in (GrabState.GRABBED, GrabState.DOWNLOADING, GrabState.DOWNLOADED, GrabState.SEEDING,
                        GrabState.IMPORTED)


class Intent(StrEnum):
    FILL = "fill"
    ADD = "add"
    REPLACE = "replace"


class Grab(Base):
    __tablename__ = "grab"

    id: Mapped[int] = mapped_column(primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id"), index=True)
    release_id: Mapped[int] = mapped_column(ForeignKey("release.id"), index=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("download_client.id"), index=True)
    #: The client's own name for the job; ``None`` until it has taken it.
    handle: Mapped[str | None] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(10), default=Intent.FILL.value)
    #: For a replace: the copy it is meant to replace (not a foreign key: copies come and go).
    target_copy_id: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(12), index=True)
    #: Waiting on a setup problem (the client is unreachable, no path mapping): never blocklisted, never counted.
    held: Mapped[bool] = mapped_column(Boolean, default=False)
    #: Why it failed, or why it is held: a code from the closed list and its details.
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: A person chose this release by hand, overriding the rules.
    forced: Mapped[bool] = mapped_column(Boolean, default=False)
    #: A failure that blocklisted its release counts toward the retry cap; nothing else does.
    counted: Mapped[bool] = mapped_column(Boolean, default=False)
    requested_by: Mapped[str] = mapped_column(String(200))
    arrival_id: Mapped[int | None] = mapped_column(ForeignKey("arrival.id"), index=True)
    #: The series this release is a bundle of, when it was taken for the whole of a wanted series (#226).
    bundle_of: Mapped[str | None] = mapped_column(String(300))
    last_progress: Mapped[float] = mapped_column(Float, default=0.0)
    last_progress_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: Since when a torrent has been waiting for its metadata.
    metadata_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    media: Mapped["Media"] = relationship("Media")
    release: Mapped["Release"] = relationship()
    client: Mapped["DownloadClient | None"] = relationship()


class SearchStatus(Base):
    """Where the search for one wanted media stands: when it was last searched, when it is next due, and whether it
    needs a person (exactly one reason, spec rule 8)."""

    __tablename__ = "search_status"

    media_id: Mapped[int] = mapped_column(ForeignKey("media.id"), primary_key=True)
    last_searched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: ``None`` means due now.
    next_search_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    backoff_step: Mapped[int] = mapped_column(Integer, default=0)
    #: Failures before this moment do not count toward the retry cap (a person asked to search again).
    retry_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    attention_code: Mapped[str | None] = mapped_column(String(60))
    attention_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class BlocklistEntry(Base):
    """A release that must not be grabbed again (spec 4.6): global, with a reason, removable by hand. Never deleted:
    removing a block sets ``removed_at`` and keeps the row as the record that it existed."""

    __tablename__ = "blocklist_entry"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: The identity: indexer and its id for the release, and the name and size, which match across indexers.
    indexer_id: Mapped[int | None] = mapped_column(ForeignKey("indexer.id"), index=True)
    guid: Mapped[str | None] = mapped_column(Text)
    name_key: Mapped[str] = mapped_column(String(500), index=True)
    size: Mapped[int | None] = mapped_column(BigInteger)
    #: What was blocked, as it was called, for the page.
    release_name: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: Who blocked it: a member's name, or the component that did.
    blocked_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    removed_by: Mapped[str | None] = mapped_column(String(200))


__all__ = ["BlocklistEntry", "ClientType", "DownloadClient", "Grab", "GrabState", "Indexer", "IndexerSource",
           "Intent", "PathMapping", "Protocol", "Release", "SearchStatus", "State"]
