"""The recycle area: removing a copy without losing it, and bringing it back (spec 4.10, ADR 0007, #189).

**Removing** a copy moves every file the library put in its folder (the parts, the extras that were carried with
them, the sidecars) into ``{root}/.libraryassembler/recycle/<id>/``, keeping their paths, and deletes the copy's
``Copy`` and ``Part`` rows. A ``RecycledCopy`` row keeps what the copy was and where each file went, so a media with no
copy left is simply "not held" and the copy can be rebuilt. Files the household put in the folder themselves are not
the library's and stay where they are. Every file is a journaled move (``organize.journaled_move``): the intent is
committed before the file is touched, exactly as for placement, and recovery settles a crash the same way.

**Restoring** checks everything first and moves nothing unless it can move everything: each file in the recycle area
must still match the size and SHA-256 recorded when it was removed (``restore_file_changed``) and each place it goes
back to must be free (``restore_place_taken``). It then moves the files back and rebuilds the ``Copy`` and ``Part``
rows as a new copy: a new id, derived (PROV ``wasDerivedFrom``) from the recycled one.

**Retention** is the household's one setting, shared with leftovers. After it a recycled copy's files are deleted and
its row stays as the record that the copy existed. Only a file the row names, found inside the root's recycle area,
is ever deleted.

**A crash** between a move and the commit is settled at the next start (``recover``, after ``recovery.recover`` has
settled the individual moves): when every file is where it is going or still where it was, the remaining moves are
made and the books are closed; when a file is in both places or in neither, the copy is marked ``failed`` with the
reason and nothing is moved or deleted to settle the doubt.

Who may remove or restore: an admin, or the member who brought the copy in (as for undo). The pages, the API and
the service layer all come through here.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import fields, prerequisites, roots
from ..library.kinds import MediaKind
from ..library.models import Copy, Part, RecycledCopy, RecycleState
from ..members.roles import Role
from ..members.service import Acting
from ..provenance import recording
from ..provenance.models import Activity, Entity, Usage
from ..provenance.recording import Cause, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from ..settings import service as settings
from . import organize, undo
from .leftovers import _empty_dirs, _inside
from .models import Item, ItemState

RECYCLE = "recycle"
OUT, IN = "out", "in"  # the way a copy's files are moving: into the recycle area, or back
#: What a recycled copy is, in the words of ``recycle_not_restorable``: "This copy cannot be restored: it is ...".
STATE_WORDS = {
    RecycleState.REMOVING.value: "still being removed",
    RecycleState.RECYCLED.value: "waiting in the recycle area",
    RecycleState.RESTORING.value: "being restored",
    RecycleState.RESTORED.value: "already restored",
    RecycleState.PURGED.value: "gone: its files were deleted when the retention period ended",
    RecycleState.FAILED.value: "stuck half way, and needs a look",
}
#: The states in which a recycled copy still has files in the recycle area, or a person has to look at it.
LIVE = (RecycleState.REMOVING.value, RecycleState.RECYCLED.value, RecycleState.RESTORING.value,
        RecycleState.FAILED.value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- who may --------------------------------------------------------------------------------------------------------


def _brought_by(session: Session, copy: Copy) -> str | None:
    """The id of the member who brought a copy in, or ``None`` when nobody did (the library, the command line)."""
    item = session.scalar(select(Item).where(Item.copy_id == copy.id))
    if item is not None:
        return undo._brought_by(session, item.arrival)
    came_back = session.scalar(select(RecycledCopy).where(RecycledCopy.restored_copy_id == copy.id)
                               .order_by(RecycledCopy.id.desc()))
    return came_back.brought_by if came_back is not None else None


def _may(acting: Acting, brought_by: str | None) -> bool:
    if acting.role is Role.ADMIN:
        return True
    return acting.member_id is not None and brought_by == str(acting.member_id)


def may_remove(session: Session, acting: Acting, copy: Copy) -> bool:
    """Whether this member may take the copy out of the library, for deciding whether to show them the button."""
    return copy.state == "organized" and _may(acting, _brought_by(session, copy))


def may_restore(acting: Acting, recycled: RecycledCopy) -> bool:
    return recycled.state == RecycleState.RECYCLED.value and _may(acting, recycled.brought_by)


# --- what a copy holds ----------------------------------------------------------------------------------------------


def _entity(session: Session, kind: EntityKind, subject: str) -> Entity | None:
    """The newest entity of a kind about a subject (a copy, a recycle record, a media), or ``None``."""
    return session.scalar(select(Entity).where(Entity.kind == kind.value, Entity.subject_id == subject)
                          .order_by(Entity.id.desc()))


def _media_entity(session: Session, media_id: int) -> list[Entity]:
    """The media's own entity, so what happens to its copies shows in the media's History panel."""
    found = _entity(session, EntityKind.MEDIA, str(media_id))
    return [found] if found is not None else []


def _recycled_entity(session: Session, recycled: RecycledCopy) -> Entity | None:
    return _entity(session, EntityKind.RECYCLED_COPY, str(recycled.id))


def _gather(session: Session, copy: Copy, root: Path, entity: Entity | None) -> list[dict[str, Any]]:
    """Every file the library holds for this copy, hashed as it is now. ``Refusal`` if a part is not there.

    Parts are the copy's rows; extras are the files its placement moved in beside them (read from the journal);
    sidecars are the ones the library writes. A file the household added is none of these and is left alone.
    """
    folder = root / (copy.folder or "")
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(role: str, relative: str, **more: Any) -> None:
        size, digest = organize._sha256(folder / relative)
        found.append({"role": role, "path": relative, "size": size, "sha256": digest, **more})
        seen.add(relative.casefold())

    for part in copy.parts:
        if not (folder / part.path).is_file():
            raise Refusal("recycle_file_missing", {"path": f"{copy.folder}/{part.path}"})
        add("part", part.path, position=part.position, duration_seconds=part.duration_seconds)
    if entity is not None:
        for entry in undo._moves_of(session, entity):
            try:
                relative = Path(entry.destination_path).relative_to(folder).as_posix()
            except ValueError:
                continue
            if relative.casefold() not in seen and (folder / relative).is_file():
                add("extra", relative)
    for name in undo.SIDECARS:
        if name.casefold() not in seen and (folder / name).is_file():
            add("sidecar", name)
    return found


# --- moving the files -----------------------------------------------------------------------------------------------


def _paths(root: Path, recycled: RecycledCopy, entry: dict[str, Any], way: str) -> tuple[Path, Path]:
    """Where one file is moving from and to."""
    library = root / (recycled.folder or "") / entry["path"]
    recycle = Path(recycled.recycle_path) / entry["path"]
    return (library, recycle) if way == OUT else (recycle, library)


def _carry_out(session: Session, acting: Acting, recycled: RecycledCopy, root: Path, used: list[Entity], way: str,
               sleep: Callable[[float], None]) -> None:
    """Move every file of the record the way ``way`` says, journaled, one after another. A file that is already
    where it is going (a retry after a crash) is not touched. Raises ``organize.Failure``."""
    for entry in recycled.files:
        source, destination = _paths(root, recycled, entry, way)
        if destination.exists() and not source.exists():
            continue
        move = organize.Move(None, source, destination, entry["path"])
        organize.journaled_move(session, acting, used, move, (entry["size"], entry["sha256"]), "move", sleep)


def _tidy_up(top: Path, folder: Path) -> None:
    """Take away the folders a removal left empty, up to the root and never beyond. Only an empty one goes."""
    current = folder
    while current != top and current.is_relative_to(top):
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


# --- removing --------------------------------------------------------------------------------------------------------


def _close_removal(session: Session, recycled: RecycledCopy, copy: Copy | None, entity: Entity | None,
                   activity: Activity) -> None:
    """The files are in the recycle area: forget the copy's rows, say so on the spine, and keep the record."""
    media_id = recycled.media_id
    if copy is not None:
        for part in list(copy.parts):
            session.delete(part)
        item = session.scalar(select(Item).where(Item.copy_id == copy.id))
        if item is not None:
            item.copy_id, item.state, item.updated_at = None, ItemState.REMOVED.value, _now()
            item.reason_code = item.reason_details = None
        session.flush()
        session.delete(copy)
        session.flush()
    recycled.state = RecycleState.RECYCLED.value
    recycled.reason_code = recycled.reason_details = None
    if entity is not None:
        entity.invalidated_by_id = activity.id
    recording.finish(
        session, activity, ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.RECYCLED_COPY, subject_id=str(recycled.id),
                             attributes={"media": media_id, "copy": recycled.copy_id, "format": recycled.format,
                                         "files": len(recycled.files)},
                             derived_from=[entity] if entity is not None else [])])
    root = roots.root_for(session, MediaKind(recycled.kind))
    if root is not None and recycled.folder:
        _tidy_up(root, root / recycled.folder)
    session.expire(recycled.media, ["copies"])
    session.flush()


def source_grab(session: Session, copy: Copy):
    """The download a copy came from (its arrival's grab), or ``None`` for a copy that was uploaded or dropped in."""
    from ..retrieval.models import Grab

    item = session.scalar(select(Item).where(Item.copy_id == copy.id))
    if item is None:
        return None
    return session.scalar(select(Grab).where(Grab.arrival_id == item.arrival_id).order_by(Grab.id.desc()))


def remove_copy(session: Session, acting: Acting, copy_id: int, *, get_it_again: bool = False,
                block_release: bool = False, as_library: bool = False,
                sleep: Callable[[float], None] = time.sleep) -> RecycledCopy:
    """Take a held copy out of the library into the recycle area.

    Everything is checked before anything is moved, so a refusal changes nothing. ``get_it_again`` also puts the
    media on the wanted list (spec 4.10: removing never re-wants by itself, and the dialog's answer defaults to no).
    ``block_release`` also blocklists the release the copy came from (#263), when it came from a download.
    ``as_library`` is for the library's own replacement of a copy it was asked to replace (#264): the person who asked
    was checked when they asked.
    """
    copy = session.get(Copy, copy_id)
    if copy is None:
        raise Refusal("copy_not_found", {"copy_id": copy_id})
    brought_by = _brought_by(session, copy)
    if not as_library and not _may(acting, brought_by):
        raise Refusal("recycle_admin_only", {"action": "Removing this copy"})
    if copy.state != "organized" or not copy.folder:
        raise Refusal("recycle_copy_not_organized", {"copy_id": copy.id, "state": copy.state})
    kind = MediaKind(copy.media.kind)
    prerequisites.require_root(session, kind)
    root = roots.root_for(session, kind)
    entity = undo._copy_entity(session, copy)
    files = _gather(session, copy, root, entity)  # every file is looked at before any is touched
    came_from = source_grab(session, copy) if block_release else None

    now = _now()
    recycled = RecycledCopy(
        media_id=copy.media_id, copy_id=copy.id, kind=kind.value, format=copy.format, folder=copy.folder,
        source=copy.source, edition_identifier=copy.edition_identifier, publisher=copy.publisher, year=copy.year,
        narrator=copy.narrator, runtime_seconds=copy.runtime_seconds, added_at=copy.added_at, files=files,
        state=RecycleState.REMOVING.value, recycle_path="", brought_by=brought_by, removed_at=now)
    session.add(recycled)
    session.flush()
    recycled.recycle_path = str(roots.working_folder(root) / RECYCLE / str(recycled.id))
    moved_with = [entity] if entity is not None else []
    activity = recording.start(session, ActivityKind.COPY_REMOVED, acting.actor, through=acting.through,
                               used=moved_with + _media_entity(session, copy.media_id))
    recycled.removed_activity_id = activity.id
    copy.state = "removing"
    session.commit()  # the intent is on disk before the first file is touched

    try:
        _carry_out(session, acting, recycled, root, moved_with, OUT, sleep)
    except organize.Failure as failure:
        _give_up(session, acting, recycled, copy, activity, root, moved_with, failure, sleep)
        raise Refusal(failure.code, failure.details, status=500) from failure
    _close_removal(session, recycled, copy, entity, activity)
    if get_it_again:
        fields.edit(session, acting, recycled.media_id, {"wanted": True})
    if came_from is not None:
        from ..retrieval import judge

        judge.block(session, acting, came_from.release, code="manual_blocked_by_member",
                    note="Its copy was removed from the library.")
    return recycled


def _give_up(session: Session, acting: Acting, recycled: RecycledCopy, copy: Copy, activity: Activity, root: Path,
             used: list[Entity], failure: organize.Failure, sleep: Callable[[float], None]) -> None:
    """A removal that could not be finished: put back what was moved if that can be done, and say why."""
    try:
        _carry_out(session, acting, recycled, root, used, IN, sleep)
        copy.state = "organized"
    except organize.Failure:
        copy.state = "failed"  # some files are in the recycle area and some are not; nothing was deleted
    recycled.state = RecycleState.FAILED.value
    recycled.reason_code = failure.code
    recycled.reason_details = reasons.record(failure.code, reasons.Outcome.INGESTION_ITEM_FAILED, failure.details)
    recording.finish(session, activity, ActivityOutcome.FAILED,
                     cause=Cause(failure.code, reasons.Outcome.INGESTION_ITEM_FAILED, failure.details))
    session.commit()


# --- restoring -------------------------------------------------------------------------------------------------------


def _check_restore(recycled: RecycledCopy, root: Path) -> None:
    """Can every file go back? ``Refusal`` if not, before anything is moved."""
    for entry in recycled.files:
        _, destination = _paths(root, recycled, entry, IN)
        if destination.exists():
            raise Refusal("restore_place_taken", {"path": f"{recycled.folder}/{entry['path']}"})
    for entry in recycled.files:
        source, _ = _paths(root, recycled, entry, IN)
        try:
            intact = source.is_file() and organize._sha256(source) == (entry["size"], entry["sha256"])
        except OSError:
            intact = False
        if not intact:
            raise Refusal("restore_file_changed", {"path": f"{recycled.folder}/{entry['path']}"})


def _close_restore(session: Session, recycled: RecycledCopy, activity: Activity) -> Copy:
    """The files are back: rebuild the copy and its parts from the record, as a new copy."""
    copy = Copy(media_id=recycled.media_id, format=recycled.format, folder=recycled.folder, state="organized",
                source=recycled.source, edition_identifier=recycled.edition_identifier, publisher=recycled.publisher,
                year=recycled.year, narrator=recycled.narrator, runtime_seconds=recycled.runtime_seconds,
                added_at=recycled.added_at)
    session.add(copy)
    session.flush()
    for entry in sorted((entry for entry in recycled.files if entry["role"] == "part"),
                        key=lambda entry: entry["position"]):
        session.add(Part(copy_id=copy.id, position=entry["position"], path=entry["path"], size=entry["size"],
                         duration_seconds=entry.get("duration_seconds"), content_hash=entry["sha256"]))
    recycled.state = RecycleState.RESTORED.value
    recycled.restored_at = _now()
    recycled.restored_copy_id = copy.id
    recycled.reason_code = recycled.reason_details = None
    before = _recycled_entity(session, recycled)
    [new] = recording.finish(
        session, activity, ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.COPY, subject_id=str(copy.id),
                             attributes={"media": copy.media_id, "format": copy.format, "state": "organized",
                                         "restored_from": recycled.id},
                             derived_from=[before] if before is not None else [])])
    # The moves that brought the files back belong to the new copy too, so a later removal finds its extras.
    if before is not None:
        for moved in session.scalars(select(Usage.activity_id).join(Activity, Activity.id == Usage.activity_id)
                                     .where(Usage.entity_id == before.id, Activity.kind == ActivityKind.MOVE.value,
                                            Activity.id > activity.id)):
            session.add(Usage(activity_id=moved, entity_id=new.id))
    root = roots.root_for(session, MediaKind(recycled.kind))
    if root is not None:
        _empty_dirs(Path(recycled.recycle_path))
    session.expire(recycled.media, ["copies"])
    session.flush()
    return copy


def restore(session: Session, acting: Acting, recycled_id: int, *,
            sleep: Callable[[float], None] = time.sleep) -> RecycledCopy:
    """Bring a recycled copy back into the library as a new copy. Nothing is moved unless all of it can be."""
    recycled = session.get(RecycledCopy, recycled_id)
    if recycled is None:
        raise Refusal("recycle_not_found", {"what": f"Recycled copy {recycled_id}"})
    if not _may(acting, recycled.brought_by):
        raise Refusal("recycle_admin_only", {"action": "Restoring this copy"})
    if recycled.state != RecycleState.RECYCLED.value:
        raise Refusal("recycle_not_restorable", {"state": STATE_WORDS[recycled.state]})
    kind = MediaKind(recycled.kind)
    prerequisites.require_root(session, kind)
    root = roots.root_for(session, kind)
    _check_restore(recycled, root)

    before = _recycled_entity(session, recycled)
    moved_with = [before] if before is not None else []
    activity = recording.start(session, ActivityKind.COPY_RESTORED, acting.actor, through=acting.through,
                               used=moved_with + _media_entity(session, recycled.media_id))
    recycled.restored_activity_id = activity.id
    recycled.state = RecycleState.RESTORING.value
    session.commit()  # the intent is on disk before the first file is touched

    try:
        _carry_out(session, acting, recycled, root, moved_with, IN, sleep)
    except organize.Failure as failure:
        try:
            _carry_out(session, acting, recycled, root, moved_with, OUT, sleep)
            recycled.state = RecycleState.RECYCLED.value  # all back in the recycle area: it can be tried again
        except organize.Failure:
            recycled.state = RecycleState.FAILED.value
            recycled.reason_code = failure.code
            recycled.reason_details = reasons.record(failure.code, reasons.Outcome.INGESTION_ITEM_FAILED,
                                                     failure.details)
        recording.finish(session, activity, ActivityOutcome.FAILED,
                         cause=Cause(failure.code, reasons.Outcome.INGESTION_ITEM_FAILED, failure.details))
        session.commit()
        raise Refusal(failure.code, failure.details, status=500) from failure
    _close_restore(session, recycled, activity)
    return recycled


def restore_copy(session: Session, acting: Acting, copy_id: int, *,
                 sleep: Callable[[float], None] = time.sleep) -> RecycledCopy:
    """Restore by the id the copy had (the API's ``POST /copies/{id}/restore``): the newest one waiting.

    SQLite may give a removed copy's id to a later copy, so the same id can have been recycled twice; the newest
    waiting one is the one meant.
    """
    found = session.scalars(select(RecycledCopy).where(RecycledCopy.copy_id == copy_id)
                            .order_by(RecycledCopy.id.desc())).all()
    if not found:
        raise Refusal("recycle_not_found", {"what": f"Copy {copy_id}"})
    waiting = next((one for one in found if one.state == RecycleState.RECYCLED.value), found[0])
    return restore(session, acting, waiting.id, sleep=sleep)


# --- retention -------------------------------------------------------------------------------------------------------


def goes_at(session: Session, recycled: RecycledCopy) -> datetime | None:
    """When a recycled copy's files will be deleted, or ``None`` if the household keeps them (or deletes at once)."""
    if str(settings.get(session, "retention_mode")) != "days":
        return None
    return recycled.removed_at + timedelta(days=int(settings.get(session, "retention_days")))


def retention_note(session: Session, recycled: RecycledCopy) -> str:
    """What the page says about how long a recycled copy is kept."""
    mode = str(settings.get(session, "retention_mode"))
    if mode == "keep":
        return "kept until you delete it"
    if mode == "delete_now":
        return "the household's setting deletes it at the next sweep"
    return f"kept until {goes_at(session, recycled).strftime('%Y-%m-%d')}"


def purge(session: Session, acting: Acting, now: datetime | None = None, *, everything: bool = False) -> int:
    """Delete the files of recycled copies whose retention is over (all of them with ``everything``). Returns how
    many copies were purged.

    ``keep`` never deletes by age. Only a file the record names, found inside a ``recycle`` folder of a working
    folder, is deleted; anything else is left, and a copy with a file that could not be deleted is tried again.
    """
    when = now or _now()
    mode = str(settings.get(session, "retention_mode"))
    if mode == "keep" and not everything:
        return 0
    cutoff = when - timedelta(days=int(settings.get(session, "retention_days")))
    purged = 0
    for recycled in session.scalars(select(RecycledCopy).where(RecycledCopy.state == RecycleState.RECYCLED.value)
                                    .order_by(RecycledCopy.id)):
        if not everything and mode == "days" and recycled.removed_at > cutoff:
            continue
        folder = Path(recycled.recycle_path)
        working = next((parent for parent in folder.parents if parent.name == roots.WORKING_FOLDER), None)
        if working is None or folder == working / RECYCLE or not _inside(folder, working / RECYCLE):
            continue
        try:
            for entry in recycled.files:
                path = folder / entry["path"]
                if _inside(path, folder):
                    path.unlink(missing_ok=True)
        except OSError:
            continue
        _empty_dirs(folder)
        recycled.state, recycled.purged_at = RecycleState.PURGED.value, when
        before = _recycled_entity(session, recycled)
        recording.record(session, ActivityKind.COPY_PURGED, acting.actor, through=acting.through,
                         outcome=ActivityOutcome.SUCCEEDED,
                         used=([before] if before is not None else []) + _media_entity(session, recycled.media_id),
                         now=when)
        purged += 1
    session.flush()
    return purged


# --- reads -----------------------------------------------------------------------------------------------------------


def waiting(session: Session) -> list[RecycledCopy]:
    """What the recycle area holds, or what needs a look, newest first."""
    return list(session.scalars(select(RecycledCopy).where(RecycledCopy.state.in_(LIVE))
                                .order_by(RecycledCopy.id.desc())))


def gone(session: Session, limit: int = 20) -> list[RecycledCopy]:
    """Copies whose files were deleted after retention: the record that they existed."""
    return list(session.scalars(select(RecycledCopy).where(RecycledCopy.state == RecycleState.PURGED.value)
                                .order_by(RecycledCopy.id.desc()).limit(limit)))


def of_media(session: Session, media_id: int) -> list[RecycledCopy]:
    """The recycled copies of one media that can be restored, newest first."""
    return list(session.scalars(select(RecycledCopy).where(RecycledCopy.media_id == media_id,
                                                           RecycledCopy.state == RecycleState.RECYCLED.value)
                                .order_by(RecycledCopy.id.desc())))


def get(session: Session, recycled_id: int) -> RecycledCopy:
    recycled = session.get(RecycledCopy, recycled_id)
    if recycled is None:
        raise Refusal("recycle_not_found", {"what": f"Recycled copy {recycled_id}"})
    return recycled


def removed_says(session: Session, recycled: RecycledCopy) -> str:
    """What a page says after a removal."""
    return (f"Moved the {recycled.format} copy of “{recycled.media.title}” to the recycle area: "
            f"{retention_note(session, recycled)}. Restore it from the Recycle page.")


def restored_says(recycled: RecycledCopy) -> str:
    return f"Restored the {recycled.format} copy of “{recycled.media.title}”. Its files are back where they were."


def sentence(recycled: RecycledCopy) -> str | None:
    return reasons.sentence(recycled.reason_code, recycled.reason_details or {}) if recycled.reason_code else None


# --- after a restart -------------------------------------------------------------------------------------------------


def _fail(session: Session, recycled: RecycledCopy, copy: Copy | None, activity: Activity | None, code: str,
          outcome: reasons.Outcome, details: dict[str, Any]) -> None:
    recycled.state = RecycleState.FAILED.value
    recycled.reason_code, recycled.reason_details = code, reasons.record(code, outcome, details)
    if copy is not None:
        copy.state = "failed"
    if activity is not None and activity.outcome == ActivityOutcome.PENDING.value:
        recording.finish(session, activity, ActivityOutcome.FAILED, cause=Cause(code, outcome, details))


def recover(session: Session, acting: Acting) -> list[tuple[int, str]]:
    """Settle every removal and restore a restart cut short. Returns ``(record id, what)``: done, failed.

    Call it after ``recovery.recover`` has settled the individual moves. Each file is where it was, where it is
    going, or somewhere that cannot be explained; only the last is a doubt, and a doubt moves and deletes nothing.
    """
    outcomes: list[tuple[int, str]] = []
    for recycled in session.scalars(select(RecycledCopy).where(RecycledCopy.state.in_(
            [RecycleState.REMOVING.value, RecycleState.RESTORING.value])).order_by(RecycledCopy.id)).all():
        way = OUT if recycled.state == RecycleState.REMOVING.value else IN
        activity = session.get(Activity, recycled.removed_activity_id if way == OUT else recycled.restored_activity_id)
        copy = session.get(Copy, recycled.copy_id) if way == OUT else None
        if copy is not None and copy.media_id != recycled.media_id:
            copy = None  # a newer copy that was given the id of the removed one
        root = roots.root_for(session, MediaKind(recycled.kind))
        if root is None:
            continue  # nothing can be worked out without the root; it is looked at again at the next start
        doubt = None
        for entry in recycled.files:
            source, destination = _paths(root, recycled, entry, way)
            if source.exists() == destination.exists():  # in both places, or in neither
                doubt = {"source": str(source), "destination": str(destination)}
                break
        if doubt is not None:
            _fail(session, recycled, copy, activity, "attention_ambiguous_recovery", reasons.Outcome.NEEDS_ATTENTION,
                  doubt)
            outcomes.append((recycled.id, "failed"))
            continue
        before = _entity_for_recovery(session, recycled, way, copy)
        used = [before] if before is not None else []
        try:
            _carry_out(session, acting, recycled, root, used, way, time.sleep)
        except organize.Failure as failure:
            _fail(session, recycled, copy, activity, failure.code, reasons.Outcome.INGESTION_ITEM_FAILED,
                  failure.details)
            outcomes.append((recycled.id, "failed"))
            continue
        if way == OUT:
            _close_removal(session, recycled, copy, before, activity)
        else:
            _close_restore(session, recycled, activity)
        outcomes.append((recycled.id, "done"))
    session.flush()
    return outcomes


def _entity_for_recovery(session: Session, recycled: RecycledCopy, way: str, copy: Copy | None) -> Entity | None:
    if way == OUT:
        return undo._copy_entity(session, copy) if copy is not None else None
    return _recycled_entity(session, recycled)


__all__ = ["IN", "LIVE", "OUT", "STATE_WORDS", "gone", "get", "goes_at", "may_remove", "may_restore", "of_media",
           "purge", "recover", "remove_copy", "removed_says", "restore", "restore_copy", "restored_says",
           "retention_note", "sentence", "waiting"]
