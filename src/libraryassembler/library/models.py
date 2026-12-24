"""The library's records: media, the identifiers it is known by, and the copies and parts that hold it (spec 3, #134).

A **media** is one book or one audiobook and exists before any copy does; "held" is derived from having a copy. An
**identifier** names one media, so two media never share one. A **copy** is one holding of a media in one format and a
**part** is one file of a copy; slice 6 (ingestion) fills them, and nothing here moves or reads a file.

Nothing is deleted: a media that is wrong is merged (slice 7), and the provenance spine keeps what it was.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime

#: How long a title may be, in characters.
TITLE_LENGTH = 500
#: Between author names in the ``authors`` column; a name never holds a semicolon, because input is split on it.
AUTHOR_SEPARATOR = "; "


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: ``book`` or ``audiobook`` (``kinds.MediaKind``); the database does not check the set, the service does.
    kind: Mapped[str] = mapped_column(String(10), index=True)
    title: Mapped[str] = mapped_column(String(TITLE_LENGTH))
    #: Author names as text, separated by "; " (spec 4.5: authors are text on a media, not records).
    authors: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str | None] = mapped_column(Text)
    #: The household wants a copy. Marking it wanted starts nothing by itself (retrieval is slice 8).
    wanted: Mapped[bool] = mapped_column(Boolean, default=False)
    #: No provider has confirmed the title and authors yet: true for a media made by hand until slice 4's providers
    #: have looked at it.
    unverified: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    identifiers: Mapped[list["Identifier"]] = relationship(back_populates="media", order_by="Identifier.id")
    copies: Mapped[list["Copy"]] = relationship(back_populates="media", order_by="Copy.id")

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


__all__ = ["AUTHOR_SEPARATOR", "Copy", "Identifier", "Media", "Part", "TITLE_LENGTH"]
