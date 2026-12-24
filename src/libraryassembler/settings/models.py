"""The household settings table: one row for each setting that has been saved (ADR 0006, #119).

A setting that was never saved has no row and reads as its default (``registry.py``). The value is stored as JSON in a
text column, so that "off" (null), numbers, lists and text are all one portable thing on every engine. A secret is
stored here in plain text, as ADR 0006 decides; the data directory's permissions are what protect it.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base, UTCDateTime


class SettingRow(Base):
    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    #: ``json.dumps`` of the typed value.
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


__all__ = ["SettingRow"]
