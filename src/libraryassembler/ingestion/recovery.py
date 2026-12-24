"""Finishing or undoing the moves a restart cut short (spec 4.9, #146).

A move writes its intent to the journal before the file is touched (``organize.move_one``). On start-up this reads the
intents that are still pending and decides, from what is on disk, and **never deletes anything to settle a doubt**:

* the destination is in place and the source is gone: the move was made, mark it done;
* a copy or a hardlink whose destination is in place and checks out by size and hash, source still there: done;
* the destination is not there and a half-made temporary file is (our own name): discard that, try the item again;
* the destination is not there and nothing was started: let the item try again;
* anything else (both ends present after a rename, nothing anywhere, a destination that does not check out) is
  ambiguous: the item fails with a reason and every file is left exactly where it is.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library.models import Copy
from ..provenance import recording
from ..provenance.models import Activity, Entity, JournalEntry, Usage
from ..provenance.recording import Cause
from ..provenance.vocabulary import ActivityOutcome, EntityKind, JournalMethod, JournalState
from . import organize
from .models import Item, ItemState


@dataclass(frozen=True, slots=True)
class Outcome:
    activity_id: int
    what: str  # done, retry or ambiguous
    item_id: int | None


def _item_of(session: Session, activity: Activity) -> Item | None:
    entity = session.scalar(select(Entity).join(Usage, Usage.entity_id == Entity.id).where(
        Usage.activity_id == activity.id, Entity.kind == EntityKind.COPY.value))
    if entity is None or entity.subject_id is None:
        return None
    return session.scalar(select(Item).where(Item.copy_id == int(entity.subject_id)))


def _checks_out(entry: JournalEntry, destination: Path) -> bool:
    try:
        if destination.stat().st_size != entry.expected_size:
            return False
        if entry.method == JournalMethod.COPY.value:
            return organize._sha256(destination) == (entry.expected_size, entry.content_hash)
    except OSError:
        return False
    return True


def recover(session: Session) -> list[Outcome]:
    """Settle every pending journal entry. Returns what was decided for each, oldest first."""
    entries = session.scalars(
        select(JournalEntry).join(Activity, Activity.id == JournalEntry.activity_id)
        .where(JournalEntry.state == JournalState.INTENDED.value, Activity.outcome == ActivityOutcome.PENDING.value)
        .order_by(JournalEntry.activity_id)).all()
    done: list[Outcome] = []
    for entry in entries:
        activity = entry.activity
        source, destination = Path(entry.source_path), Path(entry.destination_path)
        temp = Path(entry.temp_path) if entry.temp_path else None
        item = _item_of(session, activity)
        in_place, source_there = destination.exists(), source.exists()
        if in_place and (not source_there or (entry.method != JournalMethod.RENAME.value
                                              and _checks_out(entry, destination))):
            recording.finish(session, activity, ActivityOutcome.SUCCEEDED)
            what = "done"
        elif not in_place and source_there:
            if temp is not None and temp.exists():
                temp.unlink()  # a half-made copy under the library's own temporary name
            recording.finish(session, activity, ActivityOutcome.FAILED)
            if item is not None and item.state == ItemState.ORGANIZING.value:
                item.state = ItemState.IDENTIFIED.value
            what = "retry"
        else:
            details = {"source": str(source), "destination": str(destination)}
            recording.finish(session, activity, ActivityOutcome.FAILED,
                             cause=Cause("attention_ambiguous_recovery", reasons.Outcome.NEEDS_ATTENTION, details))
            if item is not None:
                item.state = ItemState.FAILED.value
                item.reason_code = "attention_ambiguous_recovery"
                item.reason_details = reasons.record("attention_ambiguous_recovery", reasons.Outcome.NEEDS_ATTENTION,
                                                     details)
                if item.copy_id and (copy := session.get(Copy, item.copy_id)) is not None:
                    copy.state = "failed"
            what = "ambiguous"
        done.append(Outcome(activity.id, what, item.id if item else None))
    session.flush()
    return done


def organize_waiting(session: Session, acting) -> list[Item]:
    """Place every item that is identified and not yet placed (including those recovery sent back to try again)."""
    waiting = session.scalars(select(Item).where(Item.state == ItemState.IDENTIFIED.value).order_by(Item.id)).all()
    return [organize.organize_item(session, acting, item) for item in waiting]


__all__ = ["Outcome", "organize_waiting", "recover"]
