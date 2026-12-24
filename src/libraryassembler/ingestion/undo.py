"""Undo: taking a placement back (spec 4.3, #147). Three levels, one rule: it never guesses.

* **One move** puts one file back where it came from.
* **A copy's organization** puts back every file of a copy, takes away the sidecars the library wrote, tidies the
  folders that are left empty, and drops the copy. The item goes back to review, saying so, and waits where it arrived:
  the next start-up must not place it again behind the person's back.
* **An arrival** does that for every copy it made.

Each file put back is a move of its own: journaled and committed before it is touched, an ``undo`` activity that
invalidates the move it reverses (an undo is a new activity, never a rewrite). Before anything is touched every file of
the undo is checked, so a refusal changes nothing. It refuses with a reason when a file's hash no longer matches
(``undo_file_changed``), when its original place is occupied (``undo_place_taken``) and when a plain member tries to
undo what somebody else brought (``undo_admin_only``). Members may undo their own uploads; admins anything.

A placement that kept its source (hardlink or copy) is undone by removing the library's redundant file, but only after
the source is found to match the hash: nothing is lost that was not still there twice.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import roots
from ..library.kinds import MediaKind
from ..library.models import Copy, Part
from ..members.roles import Role
from ..members.service import Acting
from ..provenance import recording
from ..provenance.models import Activity, Agent, Association, Entity, JournalEntry, Usage
from ..provenance.recording import Journal
from ..provenance.vocabulary import (ActivityKind, ActivityOutcome, AgentKind, AssociationRole, EntityKind,
                                     JournalMethod, JournalState)
from ..refusal import Refusal
from . import organize
from .models import Arrival, Item, ItemState

SIDECARS = ("metadata.opf", "cover.jpg", "cover.png")


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class Reversal:
    """One file to put back, checked and ready."""

    entry: JournalEntry
    library_file: Path  # where the move put it
    original: Path  # where it came from
    keep_library_file_only_if_source_missing: bool


def _arrival_of(session: Session, item: Item) -> Arrival:
    return item.arrival


def _brought_by(session: Session, arrival: Arrival) -> str | None:
    """The id of the member who made the arrival, or ``None`` for one the library or the command line made."""
    if arrival.activity_id is None:
        return None
    return session.scalar(
        select(Agent.reference).join(Association, Association.agent_id == Agent.id)
        .where(Association.activity_id == arrival.activity_id, Association.role == AssociationRole.RESPONSIBLE.value,
               Agent.kind == AgentKind.MEMBER.value))


def _may(session: Session, acting: Acting, arrival: Arrival) -> bool:
    if acting.role is Role.ADMIN:
        return True
    return acting.member_id is not None and _brought_by(session, arrival) == str(acting.member_id)


def _require(session: Session, acting: Acting, arrival: Arrival, what: str) -> None:
    if not _may(session, acting, arrival):
        raise Refusal("undo_admin_only", {"action": f"Taking back {what} that somebody else brought"})


def _copy_entity(session: Session, copy: Copy) -> Entity | None:
    return session.scalar(select(Entity).where(Entity.kind == EntityKind.COPY.value,
                                               Entity.subject_id == str(copy.id), Entity.invalidated_by_id.is_(None)))


def _moves_of(session: Session, copy_entity: Entity) -> list[JournalEntry]:
    """The finished, not yet undone moves of a copy, newest first (so they are put back in reverse order)."""
    return list(session.scalars(
        select(JournalEntry).join(Activity, Activity.id == JournalEntry.activity_id)
        .join(Usage, Usage.activity_id == Activity.id)
        .where(Usage.entity_id == copy_entity.id, Activity.kind == ActivityKind.MOVE.value,
               JournalEntry.state == JournalState.DONE.value, Activity.invalidated_by_id.is_(None))
        .order_by(JournalEntry.activity_id.desc())))


def _check(entry: JournalEntry) -> Reversal:
    """Can this move be put back? ``Refusal`` if not; nothing is touched either way."""
    library_file, original = Path(entry.destination_path), Path(entry.source_path)
    expected = (entry.expected_size, entry.content_hash)
    try:
        intact = library_file.is_file() and organize._sha256(library_file) == expected
    except OSError:
        intact = False
    if not intact:
        raise Refusal("undo_file_changed", {"path": str(library_file)})
    if original.exists():
        redundant = entry.method in (JournalMethod.HARDLINK.value, JournalMethod.COPY.value)
        try:
            same = original.is_file() and organize._sha256(original) == expected
        except OSError:
            same = False
        if not (redundant and same):
            raise Refusal("undo_place_taken", {"path": str(original)})
        return Reversal(entry, library_file, original, True)
    return Reversal(entry, library_file, original, False)


def _put_back(session: Session, acting: Acting, copy_entity: Entity, reversal: Reversal) -> Activity:
    """Make one reversal, journaled: intent committed first, then the file, then marked done."""
    entry = reversal.entry
    if reversal.keep_library_file_only_if_source_missing:
        method, temp = JournalMethod.RENAME, None  # the journal shows the library's file leaving; it is redundant
    else:
        same = reversal.original.parent.exists() and organize._same_filesystem(reversal.library_file,
                                                                               reversal.original.parent)
        method = JournalMethod.RENAME if same or not reversal.original.parent.exists() else JournalMethod.COPY
        temp = None
        if method is JournalMethod.COPY:
            temp = reversal.original.parent / f".{reversal.original.name}.undo.part"
    activity = recording.start(
        session, ActivityKind.UNDO, acting.actor, through=acting.through, used=[copy_entity],
        journal=Journal(source_path=str(reversal.library_file), destination_path=str(reversal.original),
                        method=method, expected_size=entry.expected_size, content_hash=entry.content_hash,
                        temp_path=str(temp) if temp else None))
    session.commit()
    if reversal.keep_library_file_only_if_source_missing:
        reversal.library_file.unlink()  # the source is still there and matches: this was a second copy of it
    else:
        reversal.original.parent.mkdir(parents=True, exist_ok=True)
        if method is JournalMethod.RENAME:
            os.rename(reversal.library_file, reversal.original)
        else:
            organize.copy_into_place(reversal.library_file, reversal.original, temp,
                                     (entry.expected_size, entry.content_hash), reversal.original.name, True)
    recording.finish(session, activity, ActivityOutcome.SUCCEEDED)
    entry.activity.invalidated_by_id = activity.id
    return activity


def _tidy(session: Session, copy: Copy) -> None:
    """Take away the sidecars the library wrote and any folder that is left empty, up to the root, never beyond."""
    media_kind = MediaKind(copy.media.kind)
    root = roots.root_for(session, media_kind)
    if root is None or not copy.folder:
        return
    folder = root / copy.folder
    for name in SIDECARS:
        (folder / name).unlink(missing_ok=True)
    current = folder
    while current != root and current.is_relative_to(root):
        try:
            current.rmdir()  # only an empty folder goes
        except OSError:
            break
        current = current.parent


def may_undo_copy(session: Session, acting: Acting, copy: Copy) -> bool:
    """Whether this member would be allowed to take the copy back, for deciding whether to show them the button."""
    item = session.scalar(select(Item).where(Item.copy_id == copy.id))
    return item is not None and item.state == ItemState.ORGANIZED.value and _may(session, acting, item.arrival)


def may_undo_arrival(session: Session, acting: Acting, arrival: Arrival) -> bool:
    return any(item.state == ItemState.ORGANIZED.value for item in arrival.items) and _may(session, acting, arrival)


def undo_copy(session: Session, acting: Acting, copy_id: int) -> Item:
    """Take a placed copy back out of the library (levels 1 and 2 together: every file of it)."""
    copy = session.get(Copy, copy_id)
    if copy is None:
        raise Refusal("copy_not_found", {"copy_id": copy_id})
    item = session.scalar(select(Item).where(Item.copy_id == copy.id))
    if item is None or item.state != ItemState.ORGANIZED.value:
        raise Refusal("undo_not_placed", {"what": f"Copy {copy.id}"})
    _require(session, acting, item.arrival, "a copy")
    entity = _copy_entity(session, copy)
    if entity is None:
        raise Refusal("undo_not_placed", {"what": f"Copy {copy.id}"})
    reversals = [_check(entry) for entry in _moves_of(session, entity)]  # all checked before any is touched
    last = None
    for reversal in reversals:
        last = _put_back(session, acting, entity, reversal)
    _tidy(session, copy)
    entity.invalidated_by_id = last.id if last else None
    media_id = copy.media_id
    item.copy_id = None
    item.state = ItemState.IN_REVIEW.value
    item.reason_code = "review_undone"
    item.reason_details = reasons.record("review_undone", reasons.Outcome.IN_REVIEW, {"label": item.label})
    item.updated_at = _now()
    session.flush()
    for part in session.scalars(select(Part).where(Part.copy_id == copy.id)):
        session.delete(part)
    session.flush()
    session.delete(copy)
    if last is None:  # nothing had moved, but the undo is still an act that is recorded
        recording.record(session, ActivityKind.UNDO, acting.actor, through=acting.through,
                         outcome=ActivityOutcome.SUCCEEDED, used=[entity])
    item.media_id = media_id
    session.flush()
    return item


def undo_arrival(session: Session, acting: Acting, arrival_id: int) -> list[Item]:
    """Take back every placed copy of an arrival. Nothing is touched unless the whole arrival can be taken back."""
    arrival = session.get(Arrival, arrival_id)
    if arrival is None:
        raise Refusal("arrival_not_found", {"arrival_id": arrival_id})
    placed = [item for item in arrival.items if item.state == ItemState.ORGANIZED.value]
    if not placed:
        raise Refusal("undo_not_placed", {"what": f"Arrival {arrival.id}"})
    _require(session, acting, arrival, "an upload")
    for item in placed:  # check everything first so a refusal leaves the arrival as it was
        entity = _copy_entity(session, session.get(Copy, item.copy_id))
        for entry in _moves_of(session, entity) if entity else []:
            _check(entry)
    return [undo_copy(session, acting, item.copy_id) for item in placed]


__all__ = ["Reversal", "SIDECARS", "may_undo_arrival", "may_undo_copy", "undo_arrival", "undo_copy"]
