"""The metadata cache: what a provider said, kept so a lookup is never repeated (spec 4.4, #142).

One row is the extracted records of one lookup (the claims, not the provider's raw response, which is cache and not
provenance). A refresh adds a newer row and the older ones are kept ("superseded provider records are kept").
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base, UTCDateTime


class ProviderRecordRow(Base):
    __tablename__ = "provider_record"
    __table_args__ = (Index("ix_provider_record_lookup", "provider", "lookup_key", "retrieved_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    #: What was asked: ``isbn:9780765326355`` or ``search:<title>|<authors>``, lower case.
    lookup_key: Mapped[str] = mapped_column(String(300))
    #: ``json.dumps({"records": [...]})``.
    payload: Mapped[str] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime)


__all__ = ["ProviderRecordRow"]
