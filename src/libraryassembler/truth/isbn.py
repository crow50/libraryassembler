"""Which ISBN a media keeps when a lookup lists several (#171, the household's order of 25 Dec).

Open Library lists every edition's ISBN for a work, and a media is one book. Only the most relevant one is kept; the
others stay in the kept provider record, where "where did this come from" can still find them. In order:

1. **The ISBN that identified the book**: one the media already has (typed by a member, or from its file), and then
   nothing more; or, if it has none, the one its file itself carries.
2. **The edition that matches the file**: the candidate that belongs to an edition whose publisher and year are the ones
   the file gives, where a provider says which edition an ISBN is of.
3. **The most trusted source**, when sources disagree (its trust score for titles stands for how far the library
   believes it in general).
4. **The lowest ISBN-13**, which is the same answer every time a lookup is run again.
"""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion.evidence import Evidence
from ..ingestion.models import Item
from ..library.models import Media
from ..library.names import key_of
from ..metadata.providers import Record
from . import trust


def pick(session: Session, media: Media, records: Sequence[Record]) -> str | None:
    """The one ISBN-13 to add to the media from what the providers listed, or ``None`` if it needs no more."""
    if any(item.scheme == "isbn" for item in media.identifiers):
        return None  # rule 1: it is already known by an ISBN
    files = [Evidence.from_json(item.evidence) for item in session.scalars(
        select(Item).where(Item.media_id == media.id, Item.evidence.is_not(None)))]
    carried = sorted({isbn for evidence in files for isbn in evidence.isbns})
    if carried:
        return carried[0]  # rule 1: the file itself carries one
    candidates: list[tuple[str, str]] = [(value, record.provider) for record in records
                                         for scheme, value in record.identifiers if scheme == "isbn"]
    if not candidates:
        return None
    matching = _matching(files, records)
    scores = trust.current(session)
    return min(candidates, key=lambda entry: (
        entry[0] not in matching,  # rule 2
        -round(trust.get(scores, entry[1], "title").value, 6),  # rule 3
        entry[0]))[0]  # rule 4


def _matching(files: Sequence[Evidence], records: Sequence[Record]) -> set[str]:
    """The ISBNs of the editions whose publisher and year are the ones a file gives (a field the file leaves out is
    not compared). Empty when the file says neither or no provider says which edition an ISBN is of."""
    wanted = [(key_of(evidence.publisher) if evidence.publisher else None, evidence.year) for evidence in files
              if evidence.publisher or evidence.year]
    found: set[str] = set()
    for record in records:
        for edition in record.editions:
            publishers = {key_of(name) for name in edition.get("publishers", [])}
            for publisher, year in wanted:
                if (publisher is None or publisher in publishers) and (year is None or year == edition.get("year")):
                    found.update(edition.get("isbns", []))
    return found


__all__ = ["pick"]
