"""Arrivals, items and their files (spec 3 and 4.8, #144).

An **arrival** is the job: files reaching the library from one source, waiting at their origin until organized. Each
**item** is one copy inside it, with its own state; an arrival is complete when every item is organized, in review or
failed. An **item file** is one file of an item, with its content hash. Nothing here deletes: files stay where they
arrived until they are organized.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime
from ..library.models import Media  # noqa: F401  (the relationship above names it)


class Source(StrEnum):
    """Where an arrival came from (spec 4.8). Only uploads exist so far; the others have their own slices."""

    UPLOAD = "upload"
    DROP_FOLDER = "drop_folder"
    USENET = "usenet"
    TORRENT = "torrent"
    ADOPTION = "adoption"


class ItemState(StrEnum):
    """Where an item is (spec 3). A review is not a failure, and needs attention is not review."""

    QUEUED = "queued"
    IDENTIFIED = "identified"
    IN_REVIEW = "in_review"
    UNIDENTIFIED = "unidentified"  # a person left it: it stays in staging and is not in the review queue
    ORGANIZING = "organizing"
    ORGANIZED = "organized"
    REMOVED = "removed"  # its copy was moved to the recycle area (#189); the item stays as the record of the arrival
    FAILED = "failed"


class FileRole(StrEnum):
    PART = "part"  # a file of the copy itself
    EXTRA = "extra"  # carried alongside: a cover image, .cue, .nfo, .txt
    EVIDENCE = "evidence"  # read for what it says and dropped: .opf, .json


class Arrival(Base):
    __tablename__ = "arrival"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(20))
    #: The folder the arrival waits in, as a full path (for an upload, inside the root's working folder).
    origin: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    #: The spine's activity for this arrival (who brought it, how).
    activity_id: Mapped[int | None] = mapped_column(ForeignKey("activity.id"))

    items: Mapped[list["Item"]] = relationship(back_populates="arrival", order_by="Item.id")


class Item(Base):
    __tablename__ = "item"

    id: Mapped[int] = mapped_column(primary_key=True)
    arrival_id: Mapped[int] = mapped_column(ForeignKey("arrival.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(12), index=True)
    #: What a page calls it: the file's or folder's name.
    label: Mapped[str] = mapped_column(String(300))
    #: The format of the copy: epub, m4b, mp3.
    format: Mapped[str] = mapped_column(String(20))
    #: Why it waits or failed: a code from the closed list and its details. One reason at a time.
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: What the files say about themselves, read at identification (#145).
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id"), index=True)
    copy_id: Mapped[int | None] = mapped_column(ForeignKey("copy.id"), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)

    arrival: Mapped[Arrival] = relationship(back_populates="items")
    media: Mapped["Media | None"] = relationship("Media", viewonly=True)
    files: Mapped[list["ItemFile"]] = relationship(back_populates="item", order_by="ItemFile.position")


class ItemFile(Base):
    __tablename__ = "item_file"
    __table_args__ = (UniqueConstraint("item_id", "position", name="uq_item_file_item_id_position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(10))
    #: Relative to the arrival's origin, with "/" between parts.
    path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    #: SHA-256, hex, computed as the file was received (spec section 8).
    content_hash: Mapped[str] = mapped_column(String(64), index=True)

    item: Mapped[Item] = relationship(back_populates="files")


class Leftover(Base):
    """A file an arrival left behind that no item still needs: kept in the root's leftovers area until the retention
    period is over, then deleted (spec 4.8). Never a file in a download client's folder."""

    __tablename__ = "leftover"

    id: Mapped[int] = mapped_column(primary_key=True)
    arrival_id: Mapped[int] = mapped_column(ForeignKey("arrival.id"), index=True)
    #: Where it is now, a full path inside ``{root}/.libraryassembler/leftovers/``.
    path: Mapped[str] = mapped_column(Text)
    #: Where it was in the arrival, relative to the arrival's folder.
    relative: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    moved_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


__all__ = ["Arrival", "FileRole", "Item", "ItemFile", "Leftover", "ItemState", "Source"]
