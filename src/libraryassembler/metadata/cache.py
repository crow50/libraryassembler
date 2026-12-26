"""Read and write the provider cache (spec 4.4): a lookup that was made is not made again for 90 days."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ProviderRecordRow
from .providers import Record

#: A cached answer is used until it is this old; a refresh on demand skips it.
MAX_AGE = timedelta(days=90)


def get(session: Session, provider: str, key: str, *, now: datetime | None = None,
        max_age: timedelta = MAX_AGE) -> list[Record] | None:
    """The records of the newest cached answer to this lookup that is not older than ``max_age``, or ``None``."""
    now = now or datetime.now(timezone.utc)
    row = session.scalar(select(ProviderRecordRow).where(ProviderRecordRow.provider == provider,
                                                         ProviderRecordRow.lookup_key == key)
                         .order_by(ProviderRecordRow.retrieved_at.desc(), ProviderRecordRow.id.desc()))
    if row is None or now - row.retrieved_at > max_age:
        return None
    return [Record.from_json(item) for item in json.loads(row.payload)["records"]]


def put(session: Session, provider: str, key: str, records: list[Record], *, now: datetime | None = None) -> None:
    """Keep an answer. Older answers to the same lookup stay."""
    session.add(ProviderRecordRow(provider=provider, lookup_key=key[:300],
                                  payload=json.dumps({"records": [record.to_json() for record in records]}),
                                  retrieved_at=now or datetime.now(timezone.utc)))
    session.flush()


__all__ = ["MAX_AGE", "get", "put"]
