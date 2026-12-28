"""Deleting a book for good (EJ, 28 Dec 2026: "there's no way to completely remove a book").

Sonarr's and Radarr's way: **Delete** takes the media out of the library and the Wanted list, and a tick box, off by
default, also deletes its files from disk. An admin does it (it affects the whole household; as merging does), from the
book's page or ``DELETE /api/v1/media/{id}``. It is not offered to an MCP agent (spec 4.16: nothing destructive).

What goes: the media row, its identifiers (so the same ISBN can be added again), its series places (the series stays),
its copies and parts, the recycled copies of it, its grabs and search state (a download still running is cancelled
first, nothing is blocklisted), and the wanted flag with it. A want list entry that named it, and an arrival's item,
lose the link and keep what they were. What stays: History. The spine's entities are keyed by name, not by row, so what
happened to the book is still read in the admin History page, with a "Book deleted" line saying who and when.

**Files.** Unticked, no file is touched: the library forgets the copies and the files stay where they are. Ticked, the
files the *library* put in each copy's folder (the parts, what was carried in beside them, the sidecars it wrote) and
the files of its recycled copies are deleted, and the folders that leave empty. A file the household put there is not
the library's and stays. Files are removed last, after every row is gone, so a failure part-way leaves files, not a
record pointing at nothing.

A book that another media was merged into is refused until that merge is undone. The same work's other format (an
ebook's audiobook) can be deleted in the same step when asked.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ingestion import recycle, undo
from ..ingestion.leftovers import _empty_dirs
from ..ingestion.models import Item, ItemState
from ..members.roles import Role
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from ..retrieval.models import Grab, GrabState, SearchStatus
from ..wantlists.models import WantListEntry
from . import roots
from .kinds import MediaKind
from .models import Copy, Identifier, Media, RecycledCopy, RecycleState, SeriesMembership

#: Where a recycled copy cannot be deleted from under a move that is half made.
_MOVING = (RecycleState.REMOVING.value, RecycleState.RESTORING.value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def may_delete(acting: Acting) -> bool:
    return acting.role is Role.ADMIN


def _admin_only(acting: Acting) -> None:
    if not may_delete(acting):
        raise Refusal("delete_admin_only", {"action": "Deleting a book"})


@dataclass(slots=True)
class Plan:
    """What deleting one media would take, for the confirmation page."""

    media: Media
    copies: list[Copy] = field(default_factory=list)
    recycled: list[RecycledCopy] = field(default_factory=list)
    identifiers: list[Identifier] = field(default_factory=list)
    memberships: list[SeriesMembership] = field(default_factory=list)
    live_grabs: int = 0
    #: The files deleting them would remove, and how many bytes (only counted; nothing is touched).
    files: int = 0
    size: int = 0
    #: The same work as the other format, which can be deleted in the same step.
    other_format: list[Media] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Deleted:
    media_id: int
    title: str
    kind: str
    copies: int
    files_deleted: int
    files_kept: int


def _media(session: Session, media_id: int) -> Media:
    from . import media as media_service

    return media_service.get(session, media_id)


def _check(session: Session, acting: Acting, media: Media) -> None:
    """Refuse before anything is written."""
    _admin_only(acting)
    if media.merged_into_id is not None:
        survivor = session.get(Media, media.merged_into_id)
        raise Refusal("media_merged", {"media_id": media.id, "title": media.title, "into_id": media.merged_into_id,
                                       "into_title": survivor.title if survivor else ""})
    if session.scalar(select(Media.id).where(Media.merged_into_id == media.id).limit(1)) is not None:
        raise Refusal("delete_has_merged", {"media_id": media.id, "title": media.title})
    moving = session.scalar(select(RecycledCopy.id).where(RecycledCopy.media_id == media.id,
                                                          RecycledCopy.state.in_(_MOVING)).limit(1))
    if moving is not None:
        raise Refusal("delete_not_settled", {"media_id": media.id, "title": media.title})


def _root(session: Session, media: Media) -> Path | None:
    return roots.root_for(session, MediaKind(media.kind))


def _copy_files(session: Session, copy: Copy, root: Path) -> list[Path]:
    """The files the library holds for a copy: its parts, what its placement carried in beside them (read from the
    journal) and the sidecars it wrote. Not hashed, and a missing one is simply not listed."""
    folder = root / (copy.folder or "")
    found: dict[str, Path] = {}

    def add(path: Path) -> None:
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()):
            found.setdefault(str(path), path)

    for part in copy.parts:
        add(folder / part.path)
    entity = recycle._entity(session, EntityKind.COPY, str(copy.id))
    if entity is not None:
        for entry in undo._moves_of(session, entity):
            try:
                Path(entry.destination_path).relative_to(folder)
            except ValueError:
                continue
            add(Path(entry.destination_path))
    for name in undo.SIDECARS:
        add(folder / name)
    return list(found.values())


def _recycled_files(recycled: RecycledCopy) -> list[Path]:
    """The files of a recycled copy still in the recycle area, each only if it is inside that copy's own folder."""
    top = Path(recycled.recycle_path)
    found = []
    for entry in recycled.files or []:
        path = top / entry["path"]
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(top.resolve()):
            found.append(path)
    return found


def preview(session: Session, acting: Acting, media_id: int) -> Plan:
    """What deleting this media would take. Refuses what a delete would refuse."""
    media = _media(session, media_id)
    _check(session, acting, media)
    plan = Plan(media=media, copies=list(media.copies), identifiers=list(media.identifiers),
                memberships=list(media.series_memberships))
    plan.recycled = list(session.scalars(select(RecycledCopy).where(
        RecycledCopy.media_id == media.id, RecycledCopy.state == RecycleState.RECYCLED.value)))
    plan.live_grabs = sum(1 for grab in session.scalars(select(Grab).where(Grab.media_id == media.id))
                          if GrabState(grab.state).live)
    root = _root(session, media)
    for copy in plan.copies:
        for path in _copy_files(session, copy, root) if root is not None else []:
            plan.files += 1
            plan.size += path.stat().st_size
    for recycled in plan.recycled:
        for path in _recycled_files(recycled):
            plan.files += 1
            plan.size += path.stat().st_size
    if media.work:
        plan.other_format = list(session.scalars(select(Media).where(
            Media.work == media.work, Media.id != media.id, Media.merged_into_id.is_(None)).order_by(Media.id)))
    return plan


def _delete_one(session: Session, acting: Acting, media: Media, delete_files: bool, now: datetime
                ) -> tuple[Deleted, list[Path], list[Path]]:
    """Take one media's rows away. Returns what was done and the files to delete (the caller deletes them last)."""
    from ..retrieval import grabs

    root = _root(session, media)
    to_delete: list[Path] = []
    kept = 0
    copies = list(media.copies)
    listed: list[Path] = []
    for copy in copies:
        listed.extend(_copy_files(session, copy, root) if root is not None else [])
    recycled = list(session.scalars(select(RecycledCopy).where(RecycledCopy.media_id == media.id)))
    for one in recycled:
        listed.extend(_recycled_files(one) if one.state == RecycleState.RECYCLED.value else [])
    if delete_files:
        to_delete = listed
    else:
        kept = len(listed)

    # A download still running is stopped (it leaves its client, nothing is blocklisted); then its record goes.
    for grab in list(session.scalars(select(Grab).where(Grab.media_id == media.id))):
        if GrabState(grab.state).live:
            grabs.cancel(session, acting, grab.id, now=now)
    media_entity = recycle._media_entity(session, media.id)
    before = (media.id, media.title, media.kind)

    session.execute(sql_delete(Grab).where(Grab.media_id == media.id))
    session.execute(sql_delete(SearchStatus).where(SearchStatus.media_id == media.id))
    for entry in session.scalars(select(WantListEntry).where(WantListEntry.media_id == media.id)):
        entry.media_id = None
    copy_ids = [copy.id for copy in copies]
    for item in session.scalars(select(Item).where((Item.media_id == media.id) | Item.copy_id.in_(copy_ids))):
        if item.copy_id in copy_ids:
            item.state, item.reason_code, item.reason_details = ItemState.REMOVED.value, None, None
        item.copy_id = item.media_id = None
        item.updated_at = now
    session.flush()
    for copy in copies:
        for part in list(copy.parts):
            session.delete(part)
        session.delete(copy)
    for one in recycled:
        session.delete(one)
    for identifier in list(media.identifiers):
        session.delete(identifier)
    for place in list(media.series_memberships):
        session.delete(place)
    session.flush()

    recording.record(session, ActivityKind.MEDIA_DELETED, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, used=media_entity, now=now,
                     generated=[NewEntity(EntityKind.MEDIA, subject_id=str(before[0]),
                                          attributes={"deleted": True, "title": before[1], "kind": before[2],
                                                      "copies": len(copies), "files_deleted": len(to_delete),
                                                      "files_kept": kept})])
    session.expire(media)
    session.delete(media)
    session.flush()
    return (Deleted(before[0], before[1], before[2], len(copies), len(to_delete), kept), to_delete,
            [Path(one.recycle_path) for one in recycled])


def delete_media(session: Session, acting: Acting, media_id: int, *, delete_files: bool = False,
                 also_other_format: bool = False) -> list[Deleted]:
    """Delete a media (and, when asked, the other format of the same work). Returns what was deleted.

    Refuses before it writes: ``delete_admin_only``, ``media_not_found``, ``media_merged``, ``delete_has_merged``,
    ``delete_not_settled``. The rows and their activities are one transaction; the files, when asked for, go last.
    """
    media = _media(session, media_id)
    _check(session, acting, media)
    chosen = [media]
    if also_other_format and media.work:
        for other in session.scalars(select(Media).where(Media.work == media.work, Media.id != media.id,
                                                         Media.merged_into_id.is_(None)).order_by(Media.id)):
            _check(session, acting, other)
            chosen.append(other)
    now = _now()
    results: list[Deleted] = []
    doomed: list[Path] = []
    recycle_folders: list[Path] = []
    roots_of = {one.id: _root(session, one) for one in chosen}
    for one in chosen:
        done, files, folders = _delete_one(session, acting, one, delete_files, now)
        results.append(done)
        doomed.extend(files)
        recycle_folders.extend(folders if delete_files else [])
    # Last: the files. A path that cannot be removed is left, and counted as kept.
    removed: set[str] = set()
    for path in doomed:
        try:
            path.unlink(missing_ok=True)
            removed.add(str(path))
        except OSError:
            continue
    for path in doomed:
        if str(path) in removed:
            for root in {value for value in roots_of.values() if value is not None}:
                if path.resolve().is_relative_to(root.resolve()) and ".libraryassembler" not in path.parts:
                    recycle._tidy_up(root, path.parent)
                    break
    for folder in recycle_folders:
        _empty_dirs(folder)
    return results


def sentence(done: list[Deleted]) -> str:
    """What a delete did, for the page that follows it."""
    names = " and ".join(f"“{one.title}” ({'audiobook' if one.kind == 'audiobook' else 'book'})" for one in done)
    deleted = sum(one.files_deleted for one in done)
    kept = sum(one.files_kept for one in done)
    if deleted:
        files = f" {deleted} file{'' if deleted == 1 else 's'} deleted from disk."
    elif kept:
        files = f" {kept} file{'' if kept == 1 else 's'} stay{'s' if kept == 1 else ''} on disk where they are."
    else:
        files = ""
    return f"Deleted {names}. It is out of the library and the Wanted list.{files}"


__all__ = ["Deleted", "Plan", "delete_media", "may_delete", "preview", "sentence"]
