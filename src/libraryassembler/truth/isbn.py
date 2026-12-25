"""Which ISBN a media keeps when a lookup lists several (#171, decided by the household 25 Dec).

Open Library lists every edition's ISBN for a work, and a media is one book. Only the most relevant one is kept; the
others stay in the kept provider record, where "where did this come from" can still find them. In order:

1. **The ISBN that identified the book**: one the media already has, from its file or typed by a member. Nothing more.
2. Otherwise **the most trusted source**: the candidate that came from the source with the highest trust (its score for
   titles, which stands for how far the library believes it in general).
3. If trust is tied, **the file's own metadata**, since it describes the copy that is held.
4. If still tied, the **ISBN-13 seen first**.
"""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion.evidence import Evidence
from ..ingestion.models import Item
from ..library.models import Media
from ..metadata.providers import Record
from . import sources, trust


def pick(session: Session, media: Media, records: Sequence[Record]) -> str | None:
    """The one ISBN-13 to add to the media from what the providers listed, or ``None`` if it needs no more."""
    if any(item.scheme == "isbn" for item in media.identifiers):
        return None  # rule 1: it is already known by an ISBN
    candidates: list[tuple[str, str]] = []  # (isbn, source), in the order seen
    for item in session.scalars(select(Item).where(Item.media_id == media.id, Item.evidence.is_not(None))):
        candidates += [(isbn, sources.EMBEDDED_FILE_METADATA) for isbn in Evidence.from_json(item.evidence).isbns]
    for record in records:
        candidates += [(value, record.provider) for scheme, value in record.identifiers if scheme == "isbn"]
    if not candidates:
        return None
    scores = trust.current(session)
    ranked = sorted(enumerate(candidates), key=lambda entry: (
        -round(trust.get(scores, entry[1][1], "title").value, 6),  # rule 2
        entry[1][1] != sources.EMBEDDED_FILE_METADATA,  # rule 3
        entry[0]))  # rule 4
    return ranked[0][1][0]


__all__ = ["pick"]
