"""A want list and its entries (spec 3 and 4.7, #215).

A **want list** is a durable record of what a household asked for in one go: it lives until every entry is resolved or
discarded, and a restart loses nothing. Each **entry** keeps the text it came from, what was read out of it, which
bucket matching put it in, and what became of it. Nothing here wants anything: that is a confirmation (a later ticket).
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime


class ListState(StrEnum):
    MATCHING = "matching"  # some entry has not been matched yet
    REVIEW = "review"  # every entry is in a bucket: waiting for a person to confirm or resolve
    CONFIRMED = "confirmed"  # the Matched set was confirmed and is being wanted
    DONE = "done"  # nothing is open
    DISCARDED = "discarded"


class Bucket(StrEnum):
    """Where matching put an entry (spec 4.7)."""

    PENDING = "pending"  # not matched yet
    MATCHED = "matched"
    HELD = "held"  # already in the library
    WANTED = "wanted"  # already wanted
    AMBIGUOUS = "ambiguous"
    UNMATCHED = "unmatched"
    UNVERIFIABLE = "unverifiable"
    UNPARSEABLE = "unparseable"


class EntryState(StrEnum):
    OPEN = "open"  # waiting: for matching, for a confirmation, or for a person
    QUEUED = "queued"  # confirmed, waiting its turn in the paced queue
    DONE = "done"  # wanted by this list, or already wanted or held
    DISCARDED = "discarded"


class WantList(Base):
    __tablename__ = "want_list"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    #: ``book`` or ``audiobook``: one kind to a list.
    kind: Mapped[str] = mapped_column(String(10))
    #: ``paste``, ``csv`` or ``series``.
    source: Mapped[str] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(10), index=True)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    confirmed_by: Mapped[str | None] = mapped_column(String(200))
    #: The member who confirmed it, so what the queue wants later is credited to them (the id the spine knows).
    confirmed_by_id: Mapped[int | None] = mapped_column(Integer)

    entries: Mapped[list["WantListEntry"]] = relationship(back_populates="want_list", order_by="WantListEntry.position")


class WantListEntry(Base):
    __tablename__ = "want_list_entry"

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("want_list.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    #: The line or row as it was given.
    raw: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    #: Author names separated by "; " (as on a media).
    authors: Mapped[str] = mapped_column(Text, default="")
    isbn: Mapped[str | None] = mapped_column(String(13))
    asin: Mapped[str | None] = mapped_column(String(10))
    bucket: Mapped[str] = mapped_column(String(14), index=True)
    state: Mapped[str] = mapped_column(String(10), index=True)
    #: The records matching found, as provider records (``Record.to_json``): one for Matched, several for Ambiguous,
    #: the near ones for Unmatched (suggestions, never matches).
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    #: The media this entry is, once there is one (an existing media, or the one the confirmation made).
    media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id"), index=True)
    #: Why it is Unparseable or Unverifiable, or the other way a dashed line could be read: a code and its details.
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: The other reading of a dashed line the lines did not decide: ``{"title": ..., "authors": [...]}``.
    alternative: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)

    want_list: Mapped[WantList] = relationship(back_populates="entries")


__all__ = ["Bucket", "EntryState", "ListState", "WantList", "WantListEntry"]
