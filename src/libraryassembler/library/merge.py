"""Merging two media that are the same book, and splitting them again (spec 4.10, ADR 0003, #190).

Nothing is deleted. The **loser** keeps its row, which now points at the **survivor** (``merged_into_id``) and is
hidden from the library; everything that named it moves to the survivor: its copies, the copies waiting in the recycle
area, its identifiers (an identifier names one media, so they move), its series memberships, the arrivals' items that
point at it and its wanted flag. One ``media_merged`` activity uses both media and generates the survivor's new state,
and the loser's row keeps ``merge_record``, the ids of every row that moved, so **Undo** puts each one back where it
was. A copy's files do not move: a merge changes who a copy belongs to, never where it is on disk.

* A field a member set is kept: the survivor's title, authors and description win, and the loser's stay on its row,
  shown on the survivor's page and recorded in the activity.
* A series membership of a series the survivor is already in stays on the loser (hidden with it): the survivor's place
  in that series wins. A moved primary membership steps down when the survivor already has one.
* A copy removed to the recycle area belongs to the media it was removed from, so the merge **moves** it with the rest
  (``recycled_copy.media_id`` is a foreign key to the loser); restoring it later brings it back to the survivor.
* Merging is the household's own act and an admin's: a media cannot be merged into itself, into a media of another
  kind, or when either one is already merged. Undo is refused, changing nothing, while the survivor is itself merged.

Services refuse before they write (``refusal.py``) and never commit: the request's session does.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion.models import Item
from ..members.roles import Role
from ..members.service import Acting
from ..provenance import history, recording
from ..provenance.models import Entity
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import browse
from .models import Copy, Identifier, Media, RecycledCopy, SeriesMembership


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- the rules ------------------------------------------------------------------------------------------------------


def _admin_only(acting: Acting, action: str) -> None:
    if acting.role is not Role.ADMIN:
        raise Refusal("merge_admin_only", {"action": action})


def refuse_if_merged(session: Session, media: Media) -> None:
    """``Refusal`` (``media_merged``) when the media has been merged into another, which now holds everything of it."""
    if media.merged_into_id is not None:
        survivor = session.get(Media, media.merged_into_id)
        raise Refusal("media_merged", {"media_id": media.id, "title": media.title, "into_id": survivor.id,
                                       "into_title": survivor.title})


def get_open(session: Session, media_id: int) -> Media:
    """The media with this id, or ``Refusal`` when there is none (``media_not_found``) or it was merged away."""
    from . import media as media_service  # the other way round is the usual one, so this stays local

    media = media_service.get(session, media_id)
    refuse_if_merged(session, media)
    return media


def check(session: Session, acting: Acting, media_id: int, into_id: int) -> tuple[Media, Media]:
    """The loser and the survivor of a merge that is allowed, or the ``Refusal`` that says why not. Writes nothing."""
    from . import media as media_service

    _admin_only(acting, "Merging two media")
    loser = media_service.get(session, media_id)
    survivor = media_service.get(session, into_id)
    if loser.id == survivor.id:
        raise Refusal("merge_same_media", {"media_id": loser.id, "title": loser.title})
    refuse_if_merged(session, loser)
    refuse_if_merged(session, survivor)
    if loser.kind != survivor.kind:
        words = {"book": "a book", "audiobook": "an audiobook"}
        raise Refusal("merge_kind_differs", {"title": loser.title, "kind": loser.kind,
                                             "into_title": survivor.title,
                                             "into_kind": words.get(survivor.kind, survivor.kind)})
    return loser, survivor


# --- what a merge would move ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Plan:
    """What merging two media would do, in the words the confirmation page and the API say it in."""

    loser: Media
    survivor: Media
    copies: list[Copy]
    recycled: list[RecycledCopy]
    identifiers: list[Identifier]
    memberships_moved: list[SeriesMembership]
    memberships_kept: list[SeriesMembership]
    items: list[Item]
    wanted_moves: bool
    #: Fields where the two differ: ``(label, survivor's value, loser's value)``. The survivor's is kept.
    differing: list[tuple[str, str, str]] = field(default_factory=list)


def _shown(value: str | None) -> str:
    return value if value else "(none)"


def plan(session: Session, loser: Media, survivor: Media) -> Plan:
    in_survivor = {entry.series_id for entry in survivor.series_memberships}
    moved = [entry for entry in loser.series_memberships if entry.series_id not in in_survivor]
    kept = [entry for entry in loser.series_memberships if entry.series_id in in_survivor]
    differing = [(label, _shown(a), _shown(b)) for label, a, b in (
        ("Title", survivor.title, loser.title), ("Authors", ", ".join(survivor.author_names),
                                                 ", ".join(loser.author_names)),
        ("Description", survivor.description, loser.description)) if (a or "") != (b or "")]
    return Plan(
        loser, survivor, list(loser.copies),
        list(session.scalars(select(RecycledCopy).where(RecycledCopy.media_id == loser.id).order_by(RecycledCopy.id))),
        list(loser.identifiers), moved, kept,
        list(session.scalars(select(Item).where(Item.media_id == loser.id).order_by(Item.id))),
        bool(loser.wanted), differing)


def candidates(session: Session, acting: Acting, media_id: int, query: str) -> tuple[Media, list[browse.Row]]:
    """The media to merge this one into: those of its kind that match what was typed, never itself or a merged one.

    Nothing is listed until something is typed, so the page does not offer the whole library.
    """
    _admin_only(acting, "Merging two media")
    media = get_open(session, media_id)
    if not " ".join((query or "").split()):
        return media, []
    found = browse.browse(session, media.kind, query=query)
    return media, [row for row in found.rows if row.id != media.id]


def preview(session: Session, acting: Acting, media_id: int, into_id: int) -> Plan:
    """What a merge would do, after the same refusals as the merge itself. Writes nothing."""
    loser, survivor = check(session, acting, media_id, into_id)
    return plan(session, loser, survivor)


# --- recording helpers ----------------------------------------------------------------------------------------------


def _media_entity(session: Session, media_id: int) -> Entity | None:
    return session.scalar(select(Entity).where(Entity.kind == EntityKind.MEDIA.value,
                                               Entity.subject_id == str(media_id)).order_by(Entity.id.desc()))


def _identifier_values(media: Media) -> list[str]:
    return [f"{item.scheme}:{item.value}" for item in media.identifiers]


def _memberships_value(media: Media) -> list[dict[str, Any]]:
    return [{"series_id": entry.series_id, "name": entry.series.name, "position": entry.position,
             "position_end": entry.position_end, "primary": entry.is_primary} for entry in media.series_memberships]


def _field_value(session: Session, media: Media, name: str, value: Any, uses: list[Entity]) -> NewEntity:
    """A new value of a field of one media, derived from the one before (which the activity used)."""
    previous = history.latest_value(session, media.id, name)
    if previous is not None:
        uses.append(previous)
    return NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}",
                     attributes={"field": name, "value": value}, derived_from=[previous] if previous else [])


# --- merging --------------------------------------------------------------------------------------------------------


def merge(session: Session, acting: Acting, media_id: int, into_id: int) -> Media:
    """Merge ``media_id`` (the loser) into ``into_id`` (the survivor) and return the survivor.

    Refuses before it writes: ``merge_admin_only``, ``merge_same_media``, ``merge_kind_differs``, ``media_merged``,
    ``media_not_found``. The change and its activity are one transaction.
    """
    loser, survivor = check(session, acting, media_id, into_id)
    found = plan(session, loser, survivor)
    now = _now()
    survivor_before, loser_before = _media_entity(session, survivor.id), _media_entity(session, loser.id)
    uses: list[Entity] = [entity for entity in (survivor_before, loser_before) if entity is not None]
    generated: list[NewEntity] = []

    # Series memberships first: the database allows one primary per media, so a moved one steps down if it must.
    has_primary = any(entry.is_primary for entry in survivor.series_memberships)
    moved_memberships: list[dict[str, Any]] = []
    for entry in found.memberships_moved:
        moved_memberships.append({"id": entry.id, "primary": entry.is_primary})
        if entry.is_primary and has_primary:
            entry.is_primary = False
        has_primary = has_primary or entry.is_primary
        session.flush()
        entry.media_id = survivor.id
    record: dict[str, Any] = {
        "into": survivor.id,
        "copies": [copy.id for copy in found.copies],
        "recycled": [one.id for one in found.recycled],
        "identifiers": [item.id for item in found.identifiers],
        "memberships": moved_memberships,
        "items": [item.id for item in found.items],
        "wanted": None,
    }
    for copy in found.copies:
        copy.media_id = survivor.id
    for one in found.recycled:
        one.media_id = survivor.id
    for item in found.items:
        item.media_id = survivor.id
    for identifier in found.identifiers:
        identifier.media_id = survivor.id
    values: dict[str, Any] = {"title": loser.title, "authors": loser.author_names, "description": loser.description,
                              "wanted": loser.wanted}
    if loser.wanted:
        record["wanted"] = {"survivor_before": bool(survivor.wanted)}
        survivor.wanted = True
        loser.wanted = False
    session.flush()
    session.refresh(survivor)
    session.refresh(loser)

    if found.identifiers:
        generated.append(_field_value(session, survivor, "identifiers", _identifier_values(survivor), uses))
        generated.append(_field_value(session, loser, "identifiers", [], uses))
    if found.memberships_moved:
        generated.append(_field_value(session, survivor, "series", _memberships_value(survivor), uses))
        generated.append(_field_value(session, loser, "series", _memberships_value(loser), uses))
    if loser.wanted is False and record["wanted"] is not None:
        generated.append(_field_value(session, survivor, "wanted", True, uses))
        generated.append(_field_value(session, loser, "wanted", False, uses))
    summary = {"copies": len(found.copies), "recycled_copies": len(found.recycled),
               "identifiers": len(found.identifiers), "series": len(found.memberships_moved),
               "series_kept_on_loser": len(found.memberships_kept), "items": len(found.items),
               "wanted": record["wanted"] is not None}
    activity, entities = recording.record(
        session, ActivityKind.MEDIA_MERGED, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        used=uses,
        generated=[NewEntity(EntityKind.MEDIA, subject_id=str(survivor.id),
                             attributes={"kind": survivor.kind, "title": survivor.title, "merged": loser.id,
                                         "moved": summary, "loser_values": values},
                             derived_from=[entity for entity in (survivor_before, loser_before) if entity])]
        + generated, now=now)
    loser.merged_into_id = survivor.id
    loser.merged_at = now
    loser.merged_activity_id = activity.id
    loser.merge_record = record
    session.flush()
    return survivor


# --- undoing --------------------------------------------------------------------------------------------------------


def _blocked(media: Media, problem: str) -> Refusal:
    return Refusal("merge_undo_blocked", {"title": media.title, "problem": problem})


def merged_into_here(session: Session, media: Media) -> list[Media]:
    """The media merged into this one, oldest merge first: the media page lists them with their own values."""
    found = select(Media).where(Media.merged_into_id == media.id).order_by(Media.merged_at, Media.id)
    return list(session.scalars(found))


def may_undo(acting: Acting) -> bool:
    return acting.role is Role.ADMIN


def _follow_copies(session: Session, copy_ids: set[int], survivor_id: int) -> tuple[set[int], set[int]]:
    """The copies that moved and are now on the survivor, and every recycle record of one of them.

    A copy that was removed after the merge is a recycle record of the survivor with the id it had; one that was
    restored since is a new copy, named by that record's ``restored_copy_id``. Both go back with the rest.
    """
    copies, recycled = set(copy_ids), set()
    changed = True
    while changed:
        changed = False
        for one in session.scalars(select(RecycledCopy).where(RecycledCopy.copy_id.in_(copies))):
            if one.id not in recycled:
                recycled.add(one.id)
                changed = True
            if one.restored_copy_id is not None and one.restored_copy_id not in copies:
                copies.add(one.restored_copy_id)
                changed = True
    return copies, recycled


def undo_merge(session: Session, acting: Acting, media_id: int) -> Media:
    """Split a merged media from its survivor: every row the merge moved goes back where it was. Returns the media.

    Refuses before it writes (``merge_admin_only``, ``merge_not_merged``, ``merge_undo_blocked``). It never guesses:
    while the survivor is itself merged into another, the merge cannot be undone until that one is.
    """
    from . import media as media_service

    _admin_only(acting, "Undoing a merge")
    loser = media_service.get(session, media_id)
    if loser.merged_into_id is None or not loser.merge_record:
        raise Refusal("merge_not_merged", {"media_id": loser.id, "title": loser.title})
    survivor = media_service.get(session, loser.merged_into_id)
    if survivor.merged_into_id is not None:
        raise _blocked(loser, f"“{survivor.title}” was itself merged into another media since. Undo that merge first")
    record = loser.merge_record
    merge_activity_id = loser.merged_activity_id
    survivor_before, loser_before = _media_entity(session, survivor.id), _media_entity(session, loser.id)
    uses: list[Entity] = [entity for entity in (survivor_before, loser_before) if entity is not None]
    generated: list[NewEntity] = []

    copy_ids, recycled_ids = _follow_copies(session, set(record["copies"]), survivor.id)
    recycled_ids |= set(record["recycled"])
    copies = [copy for copy in session.scalars(select(Copy).where(Copy.id.in_(copy_ids))) if
              copy.media_id == survivor.id]
    recycled = [one for one in session.scalars(select(RecycledCopy).where(RecycledCopy.id.in_(recycled_ids)))
                if one.media_id == survivor.id]
    identifiers = [item for item in session.scalars(select(Identifier).where(Identifier.id.in_(record["identifiers"])))
                   if item.media_id == survivor.id]
    items = [item for item in session.scalars(select(Item).where(Item.id.in_(record["items"])))
             if item.media_id == survivor.id]
    entries = {entry["id"]: entry["primary"] for entry in record["memberships"]}
    memberships = [entry for entry in session.scalars(select(SeriesMembership).where(
        SeriesMembership.id.in_(list(entries)))) if entry.media_id == survivor.id]

    for entry in memberships:
        entry.media_id = loser.id
        session.flush()
        if entries[entry.id]:
            entry.is_primary = True  # the loser has no other primary, so this is the only one
    for copy in copies:
        copy.media_id = loser.id
    for one in recycled:
        one.media_id = loser.id
    for item in items:
        item.media_id = loser.id
    for identifier in identifiers:
        identifier.media_id = loser.id
    wanted_back = False
    if record.get("wanted") is not None:
        loser.wanted = True
        latest = history.latest_value(session, survivor.id, "wanted")
        # The survivor's flag goes back only if the merge set it and nobody has changed it since.
        if (not record["wanted"]["survivor_before"] and survivor.wanted and latest is not None
                and latest.generated_by_id == merge_activity_id):
            survivor.wanted = False
            wanted_back = True
    session.flush()
    session.refresh(survivor)
    session.refresh(loser)

    if identifiers:
        generated.append(_field_value(session, survivor, "identifiers", _identifier_values(survivor), uses))
        generated.append(_field_value(session, loser, "identifiers", _identifier_values(loser), uses))
    if memberships:
        generated.append(_field_value(session, survivor, "series", _memberships_value(survivor), uses))
        generated.append(_field_value(session, loser, "series", _memberships_value(loser), uses))
    if record.get("wanted") is not None:
        generated.append(_field_value(session, loser, "wanted", True, uses))
        if wanted_back:
            generated.append(_field_value(session, survivor, "wanted", False, uses))
    undo, _ = recording.record(
        session, ActivityKind.UNDO, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        used=uses,
        generated=[NewEntity(EntityKind.MEDIA, subject_id=str(survivor.id),
                             attributes={"kind": survivor.kind, "title": survivor.title, "unmerged": loser.id},
                             derived_from=[entity for entity in (survivor_before, loser_before) if entity]),
                   NewEntity(EntityKind.MEDIA, subject_id=str(loser.id),
                             attributes={"kind": loser.kind, "title": loser.title, "unmerged_from": survivor.id},
                             derived_from=[entity for entity in (loser_before,) if entity])] + generated)
    merge_activity = session.get(type(undo), merge_activity_id)
    if merge_activity is not None:
        merge_activity.invalidated_by_id = undo.id  # an undo is a new activity that invalidates the one it reverses
    loser.merged_into_id = None
    loser.merged_at = None
    loser.merged_activity_id = None
    loser.merge_record = None
    session.flush()
    return loser


__all__ = ["Plan", "candidates", "check", "get_open", "may_undo", "merge", "merged_into_here", "plan", "preview",
           "refuse_if_merged", "undo_merge"]
