"""Deciding which media an arriving copy is (spec 4.8, #145). The rule is code, not a number.

In order:

1. **A shared identifier.** The ISBN or ASIN the files carry names a media of the same kind (an audiobook's ISBN is
   often its book's, and the book is another media, so only a media of the item's kind counts). Identifiers that name
   two different media are a conflict: review.
2. **The same kind, normalised title and normalised authors.** Try the full title first. A subtitle may be missing
   on one side. Conflicting subtitles, different or missing authors and multiple matches go to review.
3. **No match.** A new, non-wanted media is made when the files carry a title and authors of their own (embedded
   metadata or a package document). A file name alone is not enough to make a book up: review.

A media made here is credited to the library's ingestion, not to the member who uploaded, because its title and authors
came from the file, not from them: a metadata provider may still refine them, and a member's later edit still wins.
Nothing is written to the files.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import media as media_service
from ..library import series as series_service
from ..library.kinds import MediaKind
from ..library.models import Identifier, Media
from ..library.names import author_keys, key_of, main_title
from ..members.roles import Role
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import Actor, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import evidence as reading
from .models import Arrival, Item, ItemState, Source


def _now() -> datetime:
    return datetime.now(timezone.utc)


def library_acting(through) -> Acting:
    """The library's ingestion component, for what it makes from a file's own claims."""
    return Acting(Actor.library("ingestion"), Role.MEMBER, through, None)


@dataclass(frozen=True, slots=True)
class Decision:
    item: Item
    how: str  # identifier, exact, new or review
    media: Media | None = None


def _review(item: Item, code: str, details: dict) -> Decision:
    item.state = ItemState.IN_REVIEW.value
    item.reason_code = code
    item.reason_details = reasons.record(code, reasons.Outcome.IN_REVIEW, details)
    item.updated_at = _now()
    return Decision(item, "review")


def _held(media: Media) -> bool:
    """The media has a copy in the library."""
    return any(copy.state == "organized" for copy in media.copies)


def _held_identifier(session: Session, scheme: str, value: str) -> Media | None:
    return session.scalar(select(Media).join(Identifier).where(Identifier.scheme == scheme, Identifier.value == value))


def _title_candidates(session: Session, kind: MediaKind, title: str) -> list[Media]:
    """Prefer the full title. If none matches, compare both titles without their subtitles."""
    available = select(Media).where(Media.kind == kind.value, Media.merged_into_id.is_(None)).order_by(Media.id)
    exact = list(session.scalars(available.where(Media.title_key == key_of(title))))
    if exact:
        return exact
    main = key_of(main_title(title))
    if not main:
        return []
    # The key loses punctuation. Narrow the search in SQL, then check the actual subtitle boundary.
    # "The" on its own is a title, but key_of drops it when a subtitle follows.
    if main != "the":
        available = available.where((Media.title_key == main) | Media.title_key.like(f"{main} %"))
    return [candidate for candidate in session.scalars(available) if key_of(main_title(candidate.title)) == main]


def identify_item(session: Session, acting: Acting, item: Item, bundle_of: str | None = None) -> Decision:
    """Identify one queued item and record what was decided. An item already past ``queued`` is left alone."""
    if item.state != ItemState.QUEUED.value:
        return Decision(item, "review" if item.state == ItemState.IN_REVIEW.value else "identifier", item.media)
    kind = MediaKind(item.kind)
    found = reading.read_item(Path(item.arrival.origin), item.label, item.files)
    item.evidence = found.to_json()
    pairs = [("isbn", value) for value in found.isbns] + [("asin", value) for value in found.asins]

    holders: dict[int, Media] = {}
    for scheme, value in pairs:
        holder = _held_identifier(session, scheme, value)
        if holder is not None and holder.kind == kind.value:
            holders[holder.id] = holder
    if len(holders) > 1:
        first, second = list(holders.values())[:2]
        return _review(item, "review_conflicting_identifiers",
                       {"label": item.label, "first": first.title, "second": second.title})

    media: Media | None = None
    how = "review"
    if holders:
        media, how = next(iter(holders.values())), "identifier"
    elif found.title:
        wanted_authors = author_keys(found.authors)
        candidates = _title_candidates(session, kind, found.title)
        same = [candidate for candidate in candidates if wanted_authors and
                author_keys(candidate.author_names) == wanted_authors]
        if candidates:
            candidate = (same or candidates)[0]
            different_subtitles = (candidate.title_key != key_of(found.title) and
                                   main_title(found.title) != found.title.strip() and
                                   main_title(candidate.title) != candidate.title.strip())
            if len(same) != 1 or different_subtitles:
                return _review(item, "review_near_match",
                               {"label": item.label, "title": candidate.title, "media_id": candidate.id})
            media, how = candidate, "exact"
    if media is not None and how in ("identifier", "exact") and _held(media) \
            and item.arrival.source in (Source.UPLOAD.value, Source.DROP_FOLDER.value):
        # Nobody asked for this (it was not fetched): a second copy of a book the library holds is a person's call, so
        # it waits in review with replace, keep both and leave out as the choices (spec 4.10, #264).
        return _review(item, "review_held_media", {"label": item.label, "title": media.title, "media_id": media.id})
    if media is None and bundle_of and found.title:
        # A file of a bundle that is none of the books the library knows is not made into a new book: it waits.
        return _review(item, "review_bundle_unknown_book", {"label": item.label, "series": bundle_of})
    if media is None and found.embedded:
        usable = [(scheme, value) for scheme, value in pairs if _held_identifier(session, scheme, value) is None]
        media = media_service.create_media(session, library_acting(acting.through), kind=kind.value,
                                           title=found.title, authors=found.authors,
                                           identifier_pairs=usable, wanted=False)
        how = "new"
        if found.series:
            series_service.link(session, library_acting(acting.through), media.id, found.series,
                                position=found.series_index)
    if media is None:
        return _review(item, "review_weak_evidence", {"label": item.label})

    if how != "new":
        for scheme, value in pairs:
            try:
                media_service.add_identifier(session, library_acting(acting.through), media.id, scheme, value)
            except Refusal:
                continue  # another media holds it
    item.media_id = media.id
    item.state = ItemState.IDENTIFIED.value
    item.updated_at = _now()
    recording.record(
        session, ActivityKind.IDENTIFICATION, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.MEDIA, subject_id=str(media.id),
                             attributes={"item": item.id, "how": how, "evidence": found.source})])
    session.flush()
    return Decision(item, how, media)


def identify_arrival(session: Session, acting: Acting, arrival: Arrival, bundle_of: str | None = None
                     ) -> list[Decision]:
    """Identify every queued item of an arrival, in order. ``bundle_of`` names the series of a bundle taken for the
    whole of a wanted series: a file in it that is none of the books the library knows waits for a look."""
    return [identify_item(session, acting, item, bundle_of) for item in arrival.items
            if item.state == ItemState.QUEUED.value]


def summary(file_count: int, arrival: Arrival, decided: list[Decision]) -> str:
    """What an upload came to, in a sentence."""
    items = len(arrival.items)
    said = f"Received {file_count} file{'' if file_count == 1 else 's'} as {items} item{'' if items == 1 else 's'}."
    placed = sum(1 for decision in decided if decision.how != "review")
    waiting = sum(1 for item in arrival.items if item.state == ItemState.IN_REVIEW.value)
    if placed:
        said += f" {placed} identified."
    placed_files = sum(1 for item in arrival.items if item.state == ItemState.ORGANIZED.value)
    failed = sum(1 for item in arrival.items if item.state == ItemState.FAILED.value)
    if placed_files:
        said += f" {placed_files} placed in the library."
    if waiting:
        said += f" {waiting} need{'s' if waiting == 1 else ''} a look."
    if failed:
        said += f" {failed} failed."
    return said


__all__ = ["Decision", "summary", "identify_arrival", "identify_item", "library_acting"]
