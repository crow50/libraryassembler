"""Series and the rule that links a media to one (spec 4.5, #136).

A series is a light entity: a name and the provider ids it is known by. A media may be in several, with a place in each
and one of them primary. The linking rule is the spec's and is the only way a series is found for a media:

1. **A provider id first.** A Hardcover series id or an Audnexus series ASIN names one series.
2. **Else the exact normalised name with an overlapping primary author.** Case, punctuation and a leading "The" are
   ignored, and the media's first-listed author must be an author of a media already in that series.
3. **Else a new series.**

It never merges: two series with the same name by different authors stay apart, and a name that matches a series
nobody in it shares an author with makes a new one. Merging is an explicit household action (a later ticket).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..api.paging import paginate
from ..api.schemas import PageParams
from ..members.service import Acting
from ..provenance import history, recording
from ..provenance.models import Derivation, Entity
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import identifiers
from .names import key_of
from . import merge
from .models import SERIES_NAME_LENGTH, Media, Series, SeriesMembership

#: The largest place in a series that makes sense; stops a typo from becoming a value.
MAX_POSITION = 100000


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Match(StrEnum):
    """How the series a media was linked to was found."""

    PROVIDER_ID = "provider_id"
    NAME_AND_AUTHOR = "name_and_author"
    NEW = "new"


def clean_name(name: str) -> str:
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", name or "")).strip()
    if not key_of(text):
        raise Refusal("series_name_invalid", {"problem": "cannot be empty or only punctuation"})
    if len(text) > SERIES_NAME_LENGTH:
        raise Refusal("series_name_invalid", {"problem": f"cannot be longer than {SERIES_NAME_LENGTH} characters"})
    return text


def _place(value: float | int | None, what: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_POSITION:
        raise Refusal("series_position_invalid", {"problem": f"({what}) must be a number from 0 to {MAX_POSITION}"})
    return float(value)


def parse_place(text: str | None) -> float | None:
    """A place typed on a form: blank is none, otherwise a number such as 2 or 1.5."""
    if text is None or not text.strip():
        return None
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        raise Refusal("series_position_invalid", {"problem": "must be a number such as 2 or 1.5"}) from None


# --- reads ---------------------------------------------------------------------------------------------------------


def get(session: Session, series_id: int) -> Series:
    series = session.get(Series, series_id)
    if series is None:
        raise Refusal("series_not_found", {"series_id": series_id})
    return series


@dataclass(frozen=True, slots=True)
class SeriesPage:
    items: list[Series]
    next_cursor: str | None


def list_series(session: Session, params: PageParams | None = None) -> SeriesPage:
    """Series in the order they were made, one page of them."""
    rows, cursor = paginate(session, select(Series.id), [Series.id], params or PageParams())
    ids = [row.id for row in rows]
    loaded = {series.id: series for series in session.scalars(
        select(Series).where(Series.id.in_(ids)).options(
            selectinload(Series.memberships).selectinload(SeriesMembership.media)))}
    return SeriesPage([loaded[series_id] for series_id in ids], cursor)


def entries(series: Series) -> list[SeriesMembership]:
    """A series' members in reading order: by place, those with none last, then by title."""
    return sorted(series.members, key=lambda entry: (entry.position is None, entry.position or 0.0,
                                                     entry.media.title.casefold(), entry.id))


def whole_series_wanted(session: Session, media: Media) -> list[str]:
    """The names of the series this media is in whose whole is wanted in this media's format (#226): a release that is
    a bundle of such a series fills the media."""
    from .models import SeriesWant

    wanted = set(session.scalars(select(SeriesWant.series_id).where(SeriesWant.kind == media.kind)))
    return [entry.series.name for entry in media.series_memberships if entry.series_id in wanted]


def ensure(session: Session, name: str, openlibrary_key: str) -> Series:
    """The series Open Library calls ``openlibrary_key``, made (with no media in it yet) if the library has none. A
    series the library already knows by name but not yet by this key learns the key only through ``link``."""
    key = openlibrary_key.strip().upper()
    found = session.scalar(select(Series).where(Series.openlibrary_key == key))
    if found is None:
        clean = clean_name(name)
        found = Series(name=clean, name_key=key_of(clean), openlibrary_key=key, created_at=_now())
        session.add(found)
        session.flush()
    return found


# --- the linking rule ----------------------------------------------------------------------------------------------


def _by_provider_ids(session: Session, hardcover_id: str | None, audnexus_asin: str | None,
                     openlibrary_key: str | None = None) -> Series | None:
    found = []
    if openlibrary_key:
        found.append(session.scalar(select(Series).where(Series.openlibrary_key == openlibrary_key)))
    if hardcover_id:
        found.append(session.scalar(select(Series).where(Series.hardcover_id == hardcover_id)))
    if audnexus_asin:
        found.append(session.scalar(select(Series).where(Series.audnexus_asin == audnexus_asin)))
    distinct = {series.id: series for series in found if series is not None}
    if len(distinct) > 1:
        first, second = sorted(distinct.values(), key=lambda series: series.id)
        raise Refusal("series_ids_disagree", {"first": first.name, "second": second.name})
    return next(iter(distinct.values()), None)


def _by_name_and_author(session: Session, media: Media, key: str) -> Series | None:
    for entry in media.series_memberships:  # a series the media is already in, linked again by name
        if entry.series.name_key == key:
            return entry.series
    names = media.author_names
    if not names:
        return None
    author = key_of(names[0])
    for series in session.scalars(select(Series).where(Series.name_key == key).order_by(Series.id)):
        for member in session.scalars(select(Media).join(SeriesMembership).where(
                SeriesMembership.series_id == series.id, Media.id != media.id, Media.merged_into_id.is_(None))):
            if author in {key_of(name) for name in member.author_names}:
                return series
    return None


def _memberships_value(media: Media) -> list[dict]:
    return [{"series_id": entry.series_id, "name": entry.series.name, "position": entry.position,
             "position_end": entry.position_end, "primary": entry.is_primary}
            for entry in media.series_memberships]


@dataclass(frozen=True, slots=True)
class Linked:
    series: Series
    membership: SeriesMembership
    matched_by: Match


def link(session: Session, acting: Acting, media_id: int, name: str, *, hardcover_id: str | None = None,
         audnexus_asin: str | None = None, openlibrary_key: str | None = None, position: float | None = None,
         position_end: float | None = None, primary: bool = False) -> Linked:
    """Put a media in a series, finding or making the series by the rule above.

    The first series a media is linked to is its primary; ``primary=True`` makes this one primary instead. Linking a
    media to a series it is already in changes its place (when one is given) and nothing else. Refuses before it
    writes (``series_name_invalid``, ``series_position_invalid``, ``series_ids_disagree``, ``identifier_invalid``).
    """
    media = merge.get_open(session, media_id)
    clean = clean_name(name)
    start, end = _place(position, "position"), _place(position_end, "end")
    if end is not None and (start is None or end < start):
        raise Refusal("series_position_invalid", {"problem": "must not end before it starts, and needs a start"})
    hardcover = identifiers.normalise("hardcover", hardcover_id)[1] if hardcover_id else None
    asin = identifiers.normalise("asin", audnexus_asin)[1] if audnexus_asin else None
    key = key_of(clean)
    ol_key = openlibrary_key.strip().upper() if openlibrary_key and openlibrary_key.strip() else None
    series = _by_provider_ids(session, hardcover, asin, ol_key)
    matched = Match.PROVIDER_ID if series else None
    if series is None:
        series = _by_name_and_author(session, media, key)
        matched = Match.NAME_AND_AUTHOR if series else Match.NEW
    now = _now()
    made = series is None
    if made:
        series = Series(name=clean, name_key=key, hardcover_id=hardcover, audnexus_asin=asin, openlibrary_key=ol_key,
                        created_at=now)
        session.add(series)
    else:
        # A provider id the series lacked is learned; one it has is never replaced.
        series.hardcover_id = series.hardcover_id or hardcover
        series.audnexus_asin = series.audnexus_asin or asin
        series.openlibrary_key = series.openlibrary_key or ol_key
    session.flush()
    entry = next((item for item in media.series_memberships if item.series_id == series.id), None)
    before = _memberships_value(media)
    if entry is None:
        entry = SeriesMembership(media_id=media.id, series_id=series.id, position=start, position_end=end,
                                 is_primary=False, created_at=now)
        session.add(entry)
        media.series_memberships.append(entry)
    else:
        if start is not None:
            entry.position, entry.position_end = start, end
    if primary or not any(item.is_primary for item in media.series_memberships if item is not entry):
        for item in media.series_memberships:
            if item is not entry:
                item.is_primary = False
        session.flush()  # the database allows one primary at a time, so the old one steps down first
        entry.is_primary = True
    session.flush()
    session.refresh(media)
    after = _memberships_value(media)
    if made or after != before:
        previous = history.latest_value(session, media.id, "series")
        recording.record(
            session, ActivityKind.SERIES_LINKED, acting.actor, through=acting.through,
            outcome=ActivityOutcome.SUCCEEDED, used=[previous] if previous else [],
            generated=([NewEntity(EntityKind.SERIES, subject_id=str(series.id), attributes={"name": series.name})]
                       if made else [])
            + [NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}",
                         attributes={"field": "series", "value": after},
                         derived_from=[previous] if previous else [])])
    return Linked(series, entry, matched)


def _record_change(session: Session, acting: Acting, media: Media, before: list[dict]) -> None:
    """Say on the spine that a member changed the media's places in series, as a value derived from the one before."""
    session.flush()
    session.refresh(media)
    after = _memberships_value(media)
    if after == before:
        return
    previous = history.latest_value(session, media.id, "series")
    recording.record(
        session, ActivityKind.SERIES_LINKED, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        used=[previous] if previous else [],
        generated=[NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}",
                             attributes={"field": "series", "value": after},
                             derived_from=[previous] if previous else [])])


def _one_primary(media: Media) -> None:
    if media.series_memberships and not any(item.is_primary for item in media.series_memberships):
        media.series_memberships[0].is_primary = True


def unlink(session: Session, acting: Acting, media_id: int, series_id: int) -> Media:
    """Take a media out of a series (the series stays). Another place becomes primary if this one was. Refused
    (``series_not_linked``) when it is not in it."""
    media = merge.get_open(session, media_id)
    entry = next((item for item in media.series_memberships if item.series_id == series_id), None)
    if entry is None:
        raise Refusal("series_not_linked", {"media_id": media.id, "title": media.title})
    before = _memberships_value(media)
    media.series_memberships.remove(entry)
    session.delete(entry)
    session.flush()
    _one_primary(media)
    _record_change(session, acting, media, before)
    return media


def revert(session: Session, acting: Acting, media_id: int) -> Media:
    """Take the media's places in series back to what they were before the last change a person or the library made.

    Refused (``media_nothing_to_revert``) when there is nothing before it, or what was before was a chosen value that
    names no series the library still has. The change is recorded like any other, so it can be taken back too."""
    media = merge.get_open(session, media_id)
    latest = history.latest_value(session, media.id, "series")
    earlier = None
    if latest is not None:
        earlier = session.scalar(select(Entity).join(Derivation, Derivation.used_entity_id == Entity.id)
                                 .where(Derivation.generated_entity_id == latest.id)
                                 .order_by(Entity.created_at.desc(), Entity.id.desc()))
    wanted = (earlier.attributes or {}).get("value") if earlier is not None else None
    if not isinstance(wanted, list) or any(session.get(Series, item.get("series_id")) is None for item in wanted):
        raise Refusal("media_nothing_to_revert", {"field": "series"})
    before = _memberships_value(media)
    for entry in list(media.series_memberships):
        media.series_memberships.remove(entry)
        session.delete(entry)
    session.flush()
    now = _now()
    for item in wanted:
        media.series_memberships.append(SeriesMembership(
            media_id=media.id, series_id=item["series_id"], position=item.get("position"),
            position_end=item.get("position_end"), is_primary=bool(item.get("primary")), created_at=now))
    session.flush()
    _one_primary(media)
    _record_change(session, acting, media, before)
    return media


__all__ = ["Linked", "Match", "SeriesPage", "clean_name", "ensure", "entries", "get", "key_of", "link", "list_series",
           "parse_place", "revert", "unlink", "whole_series_wanted"]
