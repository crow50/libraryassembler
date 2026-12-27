"""A follow and what it knows about each work of its target (#244).

A **follow** is a standing instruction on a series or an author, held by the provider's key (Open Library's
``OL334747L`` for a series, ``OL6982995A`` for an author: the library has no author entity). It wants new entries by
itself (a series, in automatic mode) or suggests them. Each work of the target is an **entry** the follow remembers, so
a dismissal sticks and a book is never wanted twice.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, UTCDateTime


class Target(StrEnum):
    SERIES = "series"
    AUTHOR = "author"


class Mode(StrEnum):
    AUTOMATIC = "automatic"  # a new entry is wanted by itself
    SUGGEST = "suggest"  # a new entry is offered, and a person accepts or dismisses it


class State(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"  # kept, not synced
    FINISHED = "finished"  # a series with everything held: its follow ends
    ENDED = "ended"  # unfollowed: no more wants, the record stays


class Origin(StrEnum):
    BACKLIST = "backlist"  # on the list when the follow was made: wanted only through a backfill
    NEW = "new"  # appeared in a later sync


class EntryState(StrEnum):
    LISTED = "listed"  # a back-catalogue entry nobody has asked for
    WANTED = "wanted"  # wanted by this follow, or by a person from its suggestions or backfill
    SUGGESTED = "suggested"  # waiting for a person
    DISMISSED = "dismissed"
    EXCLUDED = "excluded"  # an author follow's filter left it out; the reason says why


class Follow(Base):
    __tablename__ = "follow"

    id: Mapped[int] = mapped_column(primary_key=True)
    target: Mapped[str] = mapped_column(String(10), index=True)
    #: The provider's key for the series or author.
    provider_key: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(300))
    #: ``["book"]``, ``["audiobook"]`` or both.
    formats: Mapped[list[str]] = mapped_column(JSON)
    mode: Mapped[str] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(10), index=True)
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: Whether the last sync could ask the provider, and what it found or why it could not.
    last_sync_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    last_sync_note: Mapped[str | None] = mapped_column(Text)

    entries: Mapped[list["FollowEntry"]] = relationship(back_populates="follow", order_by="FollowEntry.id")


class FollowEntry(Base):
    __tablename__ = "follow_entry"
    __table_args__ = (UniqueConstraint("follow_id", "work", name="uq_follow_entry_follow_id_work"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    follow_id: Mapped[int] = mapped_column(ForeignKey("follow.id"), index=True)
    #: ``openlibrary:OL27448W``.
    work: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(500))
    #: ``names.key_of`` of the main title and first author: what a dismissal is also remembered by.
    identity: Mapped[str] = mapped_column(String(600), index=True)
    authors: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[float | None] = mapped_column(Float)
    year: Mapped[int | None] = mapped_column(Integer)
    #: The provider's record, as the Add page's result carried it, so a pick makes the same media.
    record: Mapped[dict[str, Any]] = mapped_column(JSON)
    origin: Mapped[str] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(10), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)

    follow: Mapped[Follow] = relationship(back_populates="entries")


__all__ = ["EntryState", "Follow", "FollowEntry", "Mode", "Origin", "State", "Target"]
