"""Deciding which media an arriving copy is (spec 4.8, #145). The rule is code, not a number.

In order:

1. **A shared identifier.** The ISBN or ASIN the files carry names a media of the same kind (an audiobook's ISBN is
   often its book's, and the book is another media, so only a media of the item's kind counts). Identifiers that name
   two different media are a conflict: review.
2. **The same kind, normalised title and normalised authors**, all equal. The same title with different or missing
   authors is a near match: review, never a fuzzy merge.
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

from flask import current_app, has_app_context
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import media as media_service
from ..library import series as series_service
from ..library.kinds import MediaKind
from ..library.models import Identifier, Media
from ..library.names import author_keys, key_of, title_parts
from ..members.roles import Role
from ..members.service import Acting
from ..metadata import service as metadata_service
from ..metadata.providers import ProviderUnavailable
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


def _match_by_title(session: Session, kind: MediaKind, title: str, wanted_authors: frozenset[str]
                    ) -> tuple[Media | None, Media | None]:
    """Return ``(exact_match, near_match)`` for ``title`` and ``wanted_authors`` within ``kind``.

    Tries exact ``title_key`` first, then compares normalized main titles (ignoring edition tags, leading series
    prefixes, and subtitles when only one side carries a subtitle; #288, #295). Ambiguous or subtitle-conflicting
    matches are returned as ``near_match`` so they go to Review rather than silently merging or duplicating.
    """
    exact_rows = list(session.scalars(select(Media).where(Media.kind == kind.value,
                                                          Media.title_key == key_of(title),
                                                          Media.merged_into_id.is_(None))
                                      .order_by(Media.id)))
    if exact_rows:
        same = [row for row in exact_rows if wanted_authors and author_keys(row.author_names) == wanted_authors]
        if same:
            return same[0], None
        return None, exact_rows[0]

    found_base, found_sub = title_parts(title)
    if not found_base:
        return None, None
    pool = list(session.scalars(select(Media).where(Media.kind == kind.value,
                                                    Media.merged_into_id.is_(None))
                                .order_by(Media.id)))
    clean: list[Media] = []
    conflicts: list[Media] = []
    for candidate in pool:
        cand_base, cand_sub = title_parts(candidate.title)
        if cand_base != found_base:
            continue
        if cand_sub == found_sub or not cand_sub or not found_sub:
            clean.append(candidate)
        else:
            conflicts.append(candidate)
    same = [row for row in clean if wanted_authors and author_keys(row.author_names) == wanted_authors]
    if len(same) == 1:
        return same[0], None
    if len(same) > 1:
        return None, same[0]
    if clean:
        return None, clean[0]
    conflict_same = [row for row in conflicts if wanted_authors and author_keys(row.author_names) == wanted_authors]
    if conflict_same:
        return None, conflict_same[0]
    return None, None


def _held_identifier(session: Session, scheme: str, value: str) -> Media | None:
    return session.scalar(select(Media).join(Identifier).where(Identifier.scheme == scheme, Identifier.value == value))


def _match_by_work_via_isbn(session: Session, acting: Acting, kind: MediaKind, isbns: list[str]) -> dict[int, Media]:
    """Resolve arriving ISBNs to a work id via enabled metadata providers and match against ``Media.work`` (#293).

    Skipped when no non-merged media of ``kind`` carries a ``work``, when outside an app context, or under testing
    unless fake providers were installed in ``app.extensions``. Provider outages fall back cleanly to local matching.
    """
    if not isbns or not has_app_context():
        return {}
    if current_app.config.get("TESTING") and metadata_service.EXTENSION_KEY not in current_app.extensions:
        return {}
    has_works = session.scalar(select(Media.id).where(
        Media.kind == kind.value, Media.work.is_not(None), Media.merged_into_id.is_(None)).limit(1))
    if has_works is None:
        return {}
    holders: dict[int, Media] = {}
    for isbn in isbns:
        try:
            lookup = metadata_service.find(session, library_acting(acting.through), isbn=isbn)
        except (ProviderUnavailable, Refusal):
            continue
        for record in lookup.records:
            for scheme, value in record.identifiers:
                if scheme != "openlibrary":
                    continue
                work_key = f"{scheme}:{value}"
                for candidate in session.scalars(select(Media).where(
                        Media.kind == kind.value, Media.work == work_key, Media.merged_into_id.is_(None))):
                    holders[candidate.id] = candidate
    return holders


def _surnames(names: list[str]) -> set[str]:
    return {parts[-1] for parts in (key.split() for key in author_keys(names)) if parts}


def _consistent_with_target(found: reading.Evidence, target: Media) -> bool:
    """Whether embedded metadata is consistent with the single media a grab was fetched for (#287)."""
    if not found.title:
        return False
    found_base, found_sub = title_parts(found.title)
    target_base, target_sub = title_parts(target.title)
    if not found_base or found_base != target_base:
        return False
    if found_sub and target_sub and found_sub != target_sub:
        return False
    target_authors = author_keys(target.author_names)
    if not target_authors:
        return True
    found_authors = author_keys(found.authors)
    if found_authors & target_authors:
        return True
    return bool(_surnames(found.authors) & _surnames(target.author_names))


def identify_item(session: Session, acting: Acting, item: Item, bundle_of: str | None = None,
                  expected_media: Media | None = None) -> Decision:
    """Identify one queued item and record what was decided. An item already past ``queued`` is left alone.

    ``expected_media`` is the target of a single-book grab (#287): when set, consistent metadata attaches to that
    media and conflicting metadata waits in review instead of creating a duplicate media and wedging the grab.
    """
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
    near: Media | None = None
    if holders:
        media, how = next(iter(holders.values())), "identifier"
    elif found.title:
        matched, near = _match_by_title(session, kind, found.title, author_keys(found.authors))
        if matched is not None:
            media, how = matched, "exact"
    if media is None and found.isbns:
        work_holders = _match_by_work_via_isbn(session, acting, kind, found.isbns)
        if len(work_holders) > 1:
            first, second = list(work_holders.values())[:2]
            return _review(item, "review_conflicting_identifiers",
                           {"label": item.label, "first": first.title, "second": second.title})
        if work_holders:
            media, how = next(iter(work_holders.values())), "identifier"
    if expected_media is not None and expected_media.kind == kind.value and expected_media.merged_into_id is None:
        if media is not None and media.id != expected_media.id:
            return _review(item, "review_grab_mismatch",
                           {"label": item.label, "title": expected_media.title, "media_id": expected_media.id})
        if media is None and found.embedded:
            if _consistent_with_target(found, expected_media):
                media, how = expected_media, "grab"
            else:
                return _review(item, "review_grab_mismatch",
                               {"label": item.label, "title": expected_media.title, "media_id": expected_media.id})
    if media is None and near is not None:
        return _review(item, "review_near_match",
                       {"label": item.label, "title": near.title, "media_id": near.id})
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


def identify_arrival(session: Session, acting: Acting, arrival: Arrival, bundle_of: str | None = None,
                     expected_media: Media | None = None) -> list[Decision]:
    """Identify every queued item of an arrival, in order. ``bundle_of`` names the series of a bundle taken for the
    whole of a wanted series; ``expected_media`` names the target of a single-book grab."""
    return [identify_item(session, acting, item, bundle_of, expected_media=expected_media) for item in arrival.items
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
