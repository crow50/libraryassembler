"""Where the claims come from: the kept records, read as claims about a media's fields (ADR 0003's amendment).

A claim is not an entity. It is a field of a record that was kept: a provider's extracted answer in ``provider_record``
(every answer is kept, the newest of each lookup is its source's current word), or what a file said about itself in an
item's ``evidence``. Reading them never writes. A provider's answer belongs to a media when it was asked about one of
the media's own ISBNs or ASINs (a title search is not about any one media).
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..ingestion.evidence import Evidence
from ..ingestion.models import Item
from ..library.models import Identifier
from ..metadata.models import ProviderRecordRow
from ..metadata.providers import Record
from . import facts, sources


@dataclass(frozen=True, slots=True)
class FieldClaim:
    """One source's value for one field of one media, and the kept record it was read from."""

    source: str
    field: str
    value: Any
    #: ``provider_record:12`` or ``item:5``: how "where did this come from" finds the record again.
    ref: str


#: How a provider's record and a file's evidence name each field.
_RECORD = {"title": "title", "authors": "authors", "narrators": "narrators", "publisher": "publisher",
           "year": "year", "runtime_seconds": "runtime_seconds"}
_EVIDENCE = {"title": "title", "authors": "authors", "narrators": "narrators", "publisher": "publisher",
             "year": "year", "runtime_seconds": "duration_seconds"}


def _record_claims(source: str, record: Record, ref: str) -> list[FieldClaim]:
    found = [FieldClaim(source, field, getattr(record, attribute), ref) for field, attribute in _RECORD.items()
             if facts.fact_key(field, getattr(record, attribute)) is not None]
    if record.series:
        found.append(FieldClaim(source, "series", {"name": record.series, "position": record.series_position,
                                                   "asin": record.series_asin}, ref))
    return found


def _evidence_claims(evidence: Evidence, ref: str) -> list[FieldClaim]:
    found = [FieldClaim(sources.EMBEDDED_FILE_METADATA, field, getattr(evidence, attribute), ref)
             for field, attribute in _EVIDENCE.items()
             if facts.fact_key(field, getattr(evidence, attribute)) is not None]
    if evidence.series:
        found.append(FieldClaim(sources.EMBEDDED_FILE_METADATA, "series",
                                {"name": evidence.series, "position": evidence.series_index}, ref))
    return found


def descriptions(session: Session, media_ids: Collection[int] | None = None) -> dict[int, list[FieldClaim]]:
    """The descriptions providers gave, by media. A description is not a fact to vote on (ADR 0008)."""
    found: dict[int, list[FieldClaim]] = defaultdict(list)
    for media_id, rows in _answers(session, media_ids).items():
        for row in rows:
            for record in _records(row):
                if record.description:
                    found[media_id].append(FieldClaim(row.provider, "description", record.description,
                                                      f"provider_record:{row.id}"))
    return found


def collect(session: Session, media_ids: Collection[int] | None = None) -> dict[int, list[FieldClaim]]:
    """Every claim about the single-valued fields of these media (all of them if none are named), by media id."""
    found: dict[int, list[FieldClaim]] = defaultdict(list)
    for media_id, rows in _answers(session, media_ids).items():
        for row in rows:
            for record in _records(row):
                found[media_id].extend(_record_claims(row.provider, record, f"provider_record:{row.id}"))
    items = select(Item).where(Item.media_id.is_not(None), Item.evidence.is_not(None))
    if media_ids is not None:
        items = items.where(Item.media_id.in_(list(media_ids)))
    for item in session.scalars(items):
        evidence = Evidence.from_json(item.evidence)
        if evidence.source != "name":  # a file's name is the weakest evidence there is, not a claimant
            found[item.media_id].extend(_evidence_claims(evidence, f"item:{item.id}"))
    return found


def _records(row: ProviderRecordRow) -> list[Record]:
    return [Record.from_json(item) for item in json.loads(row.payload)["records"]]


def _answers(session: Session, media_ids: Collection[int] | None) -> dict[int, list[ProviderRecordRow]]:
    """The newest kept answer of each provider to each lookup by a media's own ISBN or ASIN, by media id."""
    named = select(Identifier.media_id, Identifier.scheme, Identifier.value).where(
        Identifier.scheme.in_(("isbn", "asin")))
    if media_ids is not None:
        named = named.where(Identifier.media_id.in_(list(media_ids)))
    owner = {f"{scheme}:{value}": media_id for media_id, scheme, value in session.execute(named)}
    if not owner:
        return {}
    rows = select(ProviderRecordRow).where(or_(ProviderRecordRow.lookup_key.like("isbn:%"),
                                               ProviderRecordRow.lookup_key.like("asin:%")))
    if media_ids is not None:
        rows = rows.where(ProviderRecordRow.lookup_key.in_(list(owner)))
    newest: dict[tuple[str, str], ProviderRecordRow] = {}
    for row in session.scalars(rows.order_by(ProviderRecordRow.retrieved_at, ProviderRecordRow.id)):
        newest[(row.provider, row.lookup_key)] = row  # the last one wins: the newest answer
    by_media: dict[int, list[ProviderRecordRow]] = defaultdict(list)
    for (_, key), row in newest.items():
        if key in owner:
            by_media[owner[key]].append(row)
    return by_media


__all__ = ["FieldClaim", "collect", "descriptions"]
