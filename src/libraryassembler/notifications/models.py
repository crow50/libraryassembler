"""Notification targets, their queued messages, the delivery log and what the watchers have already seen (spec 4.13).

A target is where messages go: a name, an Apprise address (a secret, write-only, kept like a connection's key) and the
events it wants. A message is queued for each target that wants its event and is sent by the worker. The delivery log
is operational and kept 30 days, not on the provenance spine; changes to a target are on the spine.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base, UTCDateTime


class Target(Base):
    __tablename__ = "notification_target"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    #: The Apprise address. A secret: never shown, never recorded, never in a log.
    address: Mapped[str] = mapped_column(Text)
    #: The event keys this target wants (``events.Event``).
    events: Mapped[list[str]] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    #: ``untested``, ``active`` or ``off``; with the reason when it is off.
    state: Mapped[str] = mapped_column(String(10), default="untested")
    reason_code: Mapped[str | None] = mapped_column(String(60))
    reason_details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: A message was dropped and no send has succeeded since (spec rule 25).
    unhealthy: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Message(Base):
    __tablename__ = "notification_message"
    __table_args__ = (Index("ix_notification_message_state_due", "state", "next_attempt_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("notification_target.id"), index=True)
    event: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    #: The address the message points at, built from the base URL when it was made; ``None`` without one.
    link: Mapped[str | None] = mapped_column(String(500))
    #: ``queued``, ``sent`` or ``dropped``.
    state: Mapped[str] = mapped_column(String(10), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Delivery(Base):
    """One line of the delivery log: a try at sending a message to a target, or a test."""

    __tablename__ = "notification_delivery"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("notification_target.id"), index=True)
    message_id: Mapped[int | None] = mapped_column(Integer)
    at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    #: ``sent``, ``failed`` (will be tried again), ``dropped`` (given up) or ``test``.
    outcome: Mapped[str] = mapped_column(String(10))
    event: Mapped[str | None] = mapped_column(String(30))
    detail: Mapped[str | None] = mapped_column(String(300))


class Seen(Base):
    """What the watchers have already told about, so each change is one message and a restart repeats none."""

    __tablename__ = "notification_seen"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(100), default="")
