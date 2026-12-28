"""A bulk job and its rows (slice 11, #265, spec 4.12): the shared preview that renaming and organizing held copies
goes through, and later adoption and relocation.

A **job** says what was asked (every held copy, or the copies of one book, series or author) and where it stands:
``planning`` (the worker is working out each copy's new place, a batch at a time), ``ready`` (the preview is built and
waits for an admin), ``running`` (confirmed; the worker moves the copies), ``done``, ``undone`` or ``cancelled``. A
**row** is one copy with where it is and where it would go; nothing moves until an admin confirms.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base, UTCDateTime


class BulkJob(Base):
    __tablename__ = "bulk_job"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: ``rename``: put held copies where the layout template says they go.
    kind: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(12), index=True)
    #: What was asked, in words ("every held book", "The Way of Kings").
    title: Mapped[str] = mapped_column(String(300))
    #: ``{"all": true}`` or ``{"copy_ids": [...]}``.
    scope: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    #: The last copy id looked at while planning, so a restart carries on.
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    seen: Mapped[int] = mapped_column(Integer, default=0)
    to_move: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    warned: Mapped[int] = mapped_column(Integer, default=0)
    moved: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class BulkRow(Base):
    __tablename__ = "bulk_row"
    __table_args__ = (Index("ix_bulk_row_job_status_id", "job_id", "status", "id"),
                      Index("ix_bulk_row_job_group", "job_id", "group_name"))

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("bulk_job.id"), index=True)
    copy_id: Mapped[int] = mapped_column(Integer)
    media_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    #: The first folder of the new place (the author, in the default layout): rows are left out by group.
    group_name: Mapped[str] = mapped_column(String(200))
    old_path: Mapped[str] = mapped_column(Text)
    new_path: Mapped[str] = mapped_column(Text)
    #: ``planned``, ``warning`` (cannot be moved: its note says why), ``moved``, ``skipped`` (found changed when it
    #: ran), ``undone``.
    status: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(String(300))
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    #: For an ebook whose file is renamed with its title: the old name to the new, so an undo can put it back.
    renames: Mapped[dict[str, str] | None] = mapped_column(JSON)
