"""The library's records: media, the identifiers it is known by, and the copies and parts that hold it (spec 3, #134).

A **media** is one book or one audiobook and exists before any copy does; "held" is derived from having a copy. An
**identifier** names one media, so two media never share one. A **copy** is one holding of a media in one format and a
**part** is one file of a copy; slice 6 (ingestion) fills them, and nothing here moves or reads a file.

Nothing is deleted: a media that is wrong is merged (slice 7), and the provenance spine keeps what it was.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (JSON, BigInteger, Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
                        text)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime

#: How long a title may be, in characters.
TITLE_LENGTH = 500
#: How long a series' name may be, in characters.
SERIES_NAME_LENGTH = 300
#: Between author names in the ``authors`` column; a name never holds a semicolon, because input is split on it.
AUTHOR_SEPARATOR = "; "


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: ``book`` or ``audiobook`` (``kinds.MediaKind``); the database does not check the set, the service does.
    kind: Mapped[str] = mapped_column(String(10), index=True)
    title: Mapped[str] = mapped_column(String(TITLE_LENGTH))
    #: ``names.key_of(title)``: what two titles are compared by, so identification finds "The Hobbit" for "hobbit!".
    title_key: Mapped[str] = mapped_column(String(TITLE_LENGTH), index=True, default="")
    #: Author names as text, separated by "; " (spec 4.5: authors are text on a media, not records).
    authors: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str | None] = mapped_column(Text)
    #: The household wants a copy. Marking it wanted starts nothing by itself (retrieval is slice 8).
    wanted: Mapped[bool] = mapped_column(Boolean, default=False)
    #: No provider has confirmed the title and authors yet: true for a media made by hand until slice 4's providers
    #: have looked at it.
    unverified: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    #: The media this one was merged into (slice 7, #190). A merged media is never deleted: it stays as a row that
    #: points at its survivor and is hidden from the library, so Undo can split the two again.
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("media.id"), index=True)
    merged_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: The ``media_merged`` activity that did it; its undo invalidates it.
    merged_activity_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"))
    #: What the merge moved, by id, so the undo puts each row back where it was (see ``library/merge.py``).
    merge_record: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: The provider work this is a form of, such as ``openlibrary:OL27448W`` (#230). An ebook and an audiobook of one
    #: work share it; an identifier cannot, because it names only one media.
    work: Mapped[str | None] = mapped_column(String(60), index=True)

    identifiers: Mapped[list["Identifier"]] = relationship(back_populates="media", order_by="Identifier.id")
    copies: Mapped[list["Copy"]] = relationship(back_populates="media", order_by="Copy.id")
    series_memberships: Mapped[list["SeriesMembership"]] = relationship(back_populates="media",
                                                                        order_by="SeriesMembership.id")

    @property
    def author_names(self) -> list[str]:
        """The authors as a list, in the order they were given."""
        return [name for name in self.authors.split(AUTHOR_SEPARATOR) if name]


class Identifier(Base):
    """One name for a media: an ISBN, an ASIN or a provider's id. A media accumulates every one it is seen under."""

    __tablename__ = "identifier"
    __table_args__ = (UniqueConstraint("scheme", "value", name="uq_identifier_scheme_value"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id"), index=True)
    #: ``identifiers.Scheme``.
    scheme: Mapped[str] = mapped_column(String(20))
    #: In the scheme's one normal form (``identifiers.normalise``), so the same name is always the same text.
    value: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    media: Mapped[Media] = relationship(back_populates="identifiers")


class Copy(Base):
    """One holding of a media in one format. Slice 6 makes them; the columns are the spec's (section 3)."""

    __tablename__ = "copy"

    id: Mapped[int] = mapped_column(primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id"), index=True)
    format: Mapped[str] = mapped_column(String(20))
    #: Where the copy lives under its kind's root; ``None`` until it is organized.
    folder: Mapped[str | None] = mapped_column(Text)
    #: Where it is in its life. Slice 6 defines the closed set; until then nothing sets it.
    state: Mapped[str] = mapped_column(String(20))
    #: Where it came from: upload, drop folder, adoption, Usenet or torrent.
    source: Mapped[str | None] = mapped_column(String(20))
    edition_identifier: Mapped[str | None] = mapped_column(String(100))
    publisher: Mapped[str | None] = mapped_column(String(200))
    year: Mapped[int | None] = mapped_column(Integer)
    narrator: Mapped[str | None] = mapped_column(String(200))
    runtime_seconds: Mapped[int | None] = mapped_column(Integer)
    added_at: Mapped[datetime] = mapped_column(UTCDateTime)

    media: Mapped[Media] = relationship(back_populates="copies")
    parts: Mapped[list["Part"]] = relationship(back_populates="copy", order_by="Part.position")


class Part(Base):
    """One file of a copy, known by its content hash."""

    __tablename__ = "part"
    __table_args__ = (
        UniqueConstraint("copy_id", "position", name="uq_part_copy_id_position"),
        Index("ix_part_content_hash", "content_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    copy_id: Mapped[int] = mapped_column(ForeignKey("copy.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    #: SHA-256, hex (spec section 8).
    content_hash: Mapped[str] = mapped_column(String(64))

    copy: Mapped[Copy] = relationship(back_populates="parts")


class RecycleState(StrEnum):
    """Where a removed copy is (spec 4.10). ``removing`` and ``restoring`` are moves a restart can find half made."""

    REMOVING = "removing"  # the intent is kept and the files are on their way to the recycle area
    RECYCLED = "recycled"  # waiting in the recycle area; can be restored until retention is over
    RESTORING = "restoring"  # on their way back
    RESTORED = "restored"  # back in the library as a new copy (``restored_copy_id``)
    PURGED = "purged"  # retention is over: the files are deleted and this row is the record that the copy existed
    FAILED = "failed"  # a restart found it half made and could not tell what was done; nothing was touched


class RecycledCopy(Base):
    """A copy that was removed from the library: what it was and where each file went (spec 4.10, #189).

    Removing a copy deletes its ``Copy`` and ``Part`` rows, so a media with none left is "not held". This row is what
    restoring rebuilds them from, and after retention it is the record that the copy existed: it is never deleted. The
    columns after ``added_at`` are the copy's own, as they were. ``files`` is a list of
    ``{"role": "part" | "extra" | "sidecar", "path": relative to the copy's folder, "size", "sha256", "position",
    "duration_seconds"}``; ``position`` and ``duration_seconds`` are the part's, and the other roles have none.
    """

    __tablename__ = "recycled_copy"
    __table_args__ = (Index("ix_recycled_copy_state_removed_at", "state", "removed_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id"), index=True)
    #: The id the copy had. Not a foreign key: the row it names is gone, and a restored copy gets a new id.
    copy_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(10))
    format: Mapped[str] = mapped_column(String(20))
    folder: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(20))
    edition_identifier: Mapped[str | None] = mapped_column(String(100))
    publisher: Mapped[str | None] = mapped_column(String(200))
    year: Mapped[int | None] = mapped_column(Integer)
    narrator: Mapped[str | None] = mapped_column(String(200))
    runtime_seconds: Mapped[int | None] = mapped_column(Integer)
    added_at: Mapped[datetime] = mapped_column(UTCDateTime)
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(12))
    #: The folder in the root's recycle area that holds the files, as a full path.
    recycle_path: Mapped[str] = mapped_column(Text)
    #: The id of the member who brought the copy in, as for undo: who may take it out and bring it back.
    brought_by: Mapped[str | None] = mapped_column(String(64))
    removed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    removed_activity_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"))
    restored_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    restored_activity_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"))
    restored_copy_id: Mapped[int | None] = mapped_column(Integer)
    purged_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: Why it is ``failed``: a code from the closed list and its details, as on an item.
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    media: Mapped[Media] = relationship()


class Series(Base):
    """A light entity: a name and the provider ids it is known by. No description, cover or author list (spec 3)."""

    __tablename__ = "series"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(SERIES_NAME_LENGTH))
    #: ``series.name_key``: the name with case, punctuation and a leading "The" ignored. Not unique: two series by
    #: different authors may share a name, and the library never merges on its own.
    name_key: Mapped[str] = mapped_column(String(SERIES_NAME_LENGTH), index=True)
    hardcover_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    audnexus_asin: Mapped[str | None] = mapped_column(String(10), unique=True)
    #: Open Library's key for the series (``OL334747L``), which lists the whole of it (#230).
    openlibrary_key: Mapped[str | None] = mapped_column(String(20), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    memberships: Mapped[list["SeriesMembership"]] = relationship(back_populates="series")

    @property
    def members(self) -> list["SeriesMembership"]:
        """The memberships of media that are in the library: a media merged into another is not counted."""
        return [entry for entry in self.memberships if entry.media.merged_into_id is None]


class SeriesWant(Base):
    """The household wants the whole of a series in one format (#232). It is what a series bundle is matched against
    (#226) and what a follow extends (slice 10); wanting a series twice changes nothing."""

    __tablename__ = "series_want"
    __table_args__ = (UniqueConstraint("series_id", "kind", name="uq_series_want_series_id_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    #: ``book`` or ``audiobook``.
    kind: Mapped[str] = mapped_column(String(10))
    #: The member who asked, as the spine knows them (the id, and the name at the time).
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    series: Mapped[Series] = relationship()


class SeriesMembership(Base):
    """A media's place in a series: where it stands, and whether this is the series that names it (spec 3, 4.5)."""

    __tablename__ = "series_membership"
    __table_args__ = (
        UniqueConstraint("media_id", "series_id", name="uq_series_membership_media_id_series_id"),
        # Several series per media, one primary: it fills the series token and the sidecar.
        Index("uq_series_membership_one_primary", "media_id", unique=True,
              sqlite_where=text("is_primary"), postgresql_where=text("is_primary")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id"), index=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    #: Optional decimal, so 0.5 and 1.5 fit. An omnibus covers a range: ``position`` to ``position_end``.
    position: Mapped[float | None] = mapped_column(Float)
    position_end: Mapped[float | None] = mapped_column(Float)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    media: Mapped[Media] = relationship(back_populates="series_memberships")
    series: Mapped[Series] = relationship(back_populates="memberships")


__all__ = ["AUTHOR_SEPARATOR", "Copy", "Identifier", "Media", "Part", "RecycleState", "RecycledCopy", "Series",
           "SeriesMembership", "SeriesWant", "TITLE_LENGTH", "SERIES_NAME_LENGTH"]
