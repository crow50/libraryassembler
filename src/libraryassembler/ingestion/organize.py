"""Putting an identified copy in the library: layout, journal-first placement, sidecars (spec 4.9, #146).

For each identified item: work out its folder from the kind's template (a second copy of a media gets a sibling folder,
never an overwrite), then for every file write the intent to the journal and **commit it**, make the move, and mark it
done. The commit is the one the rule needs: a restart must be able to find an intent whose move was cut short
(``recovery.py``). The moves in a copy are independent, so a retry after a crash carries on with what is not yet
in place.

Placement is by source (uploads move): on one filesystem a rename; across filesystems a copy to a temporary name in the
destination folder, checked by size and SHA-256, renamed into place and only then is the source removed. A hardlink or
copy placement keeps the source. Nothing is ever overwritten and nothing is deleted to settle a doubt.
"""
from __future__ import annotations

import errno
import hashlib
import os
import posixpath
import shutil
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from .. import reasons
from ..library import layout, roots
from ..library.kinds import MediaKind
from ..library.models import Copy, Part
from ..members.service import Acting
from ..provenance import recording
from ..provenance.models import Entity
from ..provenance.recording import Cause, Journal, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, JournalMethod
from ..settings import service as settings
from . import sidecars
from .evidence import Evidence
from .models import FileRole, Item, ItemFile, ItemState

#: Errors worth trying again: the disk is busy or the share has gone away for a moment (spec 4.8).
TRANSIENT = frozenset({errno.EBUSY, errno.EAGAIN, errno.EIO, errno.ETIMEDOUT, errno.ESTALE, errno.ENETDOWN,
                       errno.ENETUNREACH, errno.EHOSTDOWN, errno.EHOSTUNREACH})
#: Three attempts, waiting this long before each retry: 1 minute and 5 minutes are the spec's; here the wait is in the
#: request, so it is the shortest that still lets a busy disk breathe.
BACKOFF = (1.0, 5.0)
CHUNK = 1024 * 1024
COVER_NAMES = {"cover.jpg", "cover.jpeg", "cover.png"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Failure(Exception):
    """An item cannot be organized: a code from the closed list and its details."""

    def __init__(self, code: str, details: dict) -> None:
        super().__init__(code)
        self.code, self.details = code, details


@dataclass(frozen=True, slots=True)
class Move:
    #: The item's file; ``None`` for a move that is not an item's (to and from the recycle area).
    file: ItemFile | None
    source: Path
    destination: Path
    relative: str  # destination relative to the copy's folder, "/" between parts


@dataclass(frozen=True, slots=True)
class Plan:
    folder: Path
    relative_folder: str  # relative to the root
    moves: list[Move]


class Collision(Exception):
    """No free name for the folder or a file: the item goes to review."""

    def __init__(self, folder: str) -> None:
        super().__init__(folder)
        self.folder = folder


def values_of(item: Item, evidence: Evidence) -> dict[str, str]:
    media = item.media
    primary = next((entry for entry in media.series_memberships if entry.is_primary), None)
    asin = evidence.asins[0] if evidence.asins else next((i.value for i in media.identifiers if i.scheme == "asin"), "")
    isbn = evidence.isbns[0] if evidence.isbns else next((i.value for i in media.identifiers if i.scheme == "isbn"), "")
    return {"Author": layout.author_folder(media.author_names), "Title": media.title,
            "Series": primary.series.name if primary else "",
            "SeriesPosition": layout.padded(primary.position if primary else None),
            "Year": str(evidence.year or ""),
            "Narrator": evidence.narrators[0] if evidence.narrators else "", "ASIN": asin, "ISBN": isbn,
            "Format": item.format}


def _listing(folder: Path) -> list[str]:
    try:
        return os.listdir(folder)
    except FileNotFoundError:
        return []


def _existing(parent: Path, name: str) -> str:
    """The folder already in ``parent`` that is ``name`` apart from case, else ``name``: one author, one folder."""
    return next((entry for entry in _listing(parent) if entry.casefold() == name.casefold()), name)


def plan(session: Session, item: Item, root: Path, evidence: Evidence, folder: Path | None = None) -> Plan:
    """Where every file of the item goes. Raises ``Collision`` when a folder or a file name cannot be made free.

    ``folder`` is the folder an earlier attempt for this item chose and began to fill: a retry carries on in it
    instead of finding it taken and making a sibling.
    """
    values = values_of(item, evidence)
    if folder is None:
        components = layout.render(roots.layout_for(session, MediaKind(item.kind)), values)
        parent = root
        for name in components[:-1]:
            parent = parent / _existing(parent, name)
        base = components[-1]
        siblings = layout.sibling_names(base, narrator=values["Narrator"], year=values["Year"],
                                        format=values["Format"])
        chosen = layout.free_name([base, *siblings], _listing(parent))
        if chosen is None:
            raise Collision(str(parent.relative_to(root) / base))
        folder = parent / chosen

    parts = [file for file in item.files if file.role == FileRole.PART.value]
    carried = [file for file in item.files if file.role == FileRole.EXTRA.value]
    moves: list[Move] = []
    prefix = posixpath.dirname(parts[0].path) if parts else ""
    names: set[str] = set()

    def add(file: ItemFile, relative: str) -> None:
        pieces = [layout.component(piece) for piece in relative.split("/")]
        relative = "/".join(pieces)
        if relative.casefold() in names:
            raise Collision(f"{folder.name}/{relative}")
        names.add(relative.casefold())
        moves.append(Move(file, Path(item.arrival.origin) / file.path, folder / relative, relative))

    if item.kind == MediaKind.BOOK.value:
        for file in parts:
            add(file, layout.file_name(media_title(item), values["Author"], posixpath.splitext(file.path)[1][1:]))
    else:
        for file in parts:
            add(file, file.path[len(prefix) + 1:] if prefix and file.path.startswith(prefix + "/") else file.path)
    for file in carried:
        basename = posixpath.basename(file.path)
        if basename.casefold() in COVER_NAMES:
            basename = "cover" + posixpath.splitext(basename)[1].lower().replace(".jpeg", ".jpg")
        add(file, basename)
    return Plan(folder, str(folder.relative_to(root)).replace(os.sep, "/"), moves)


def media_title(item: Item) -> str:
    return item.media.title


# --- one move --------------------------------------------------------------------------------------------------------


def _sha256(path: Path) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def _same_filesystem(source: Path, folder: Path) -> bool:
    return os.stat(source).st_dev == os.stat(folder).st_dev


def route(setting: str, same_filesystem: bool) -> tuple[JournalMethod, bool]:
    """How one file is placed, and whether the source is removed afterwards: ``(method, remove_source)``."""
    if setting == "hardlink":
        return (JournalMethod.HARDLINK, False) if same_filesystem else (JournalMethod.COPY, False)
    if setting == "copy":
        return JournalMethod.COPY, False
    return (JournalMethod.RENAME, False) if same_filesystem else (JournalMethod.COPY, True)


def perform(move: Move, method: JournalMethod, remove_source: bool, temp: Path | None,
            expected: tuple[int, str]) -> None:
    """Make one placement. Never overwrites: a name that is taken is an error, and the source stays unless the file
    is verified in place."""
    if move.destination.exists():
        raise FileExistsError(errno.EEXIST, "the destination is already there", str(move.destination))
    if method is JournalMethod.RENAME:
        os.rename(move.source, move.destination)
        if os.stat(move.destination).st_size != expected[0]:
            raise Failure("ingest_unreadable_or_corrupt", {"path": move.relative, "error": "its size changed"})
    elif method is JournalMethod.HARDLINK:
        os.link(move.source, move.destination)
    else:
        assert temp is not None
        copy_into_place(move.source, move.destination, temp, expected, move.relative, remove_source)


def copy_into_place(source: Path, destination: Path, temp: Path, expected: tuple[int, str], shown: str,
                    remove_source: bool) -> None:
    """Copy to a temporary name beside the destination, check size and SHA-256, rename into place, and only then
    remove the source (when asked). The temporary file is the library's own and goes if anything fails."""
    try:
        with open(source, "rb") as reading, open(temp, "wb") as out:
            shutil.copyfileobj(reading, out, CHUNK)
        if _sha256(temp) != expected:
            raise Failure("ingest_unreadable_or_corrupt",
                          {"path": shown, "error": "the copy did not match the original"})
        os.rename(temp, destination)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    if remove_source:
        source.unlink()


def _already_in_place(move: Move) -> bool:
    return (move.destination.exists() and not move.source.exists()
            and move.destination.stat().st_size == move.file.size)


def move_one(session: Session, acting: Acting, copy_entity: Entity, move: Move, setting: str,
             sleep: Callable[[float], None]) -> None:
    """Journal, commit, place, mark done. Raises ``Failure`` when it cannot be done."""
    if _already_in_place(move):
        return  # a retry after a crash: this one was finished
    if not move.source.exists():
        raise Failure("ingest_unreadable_or_corrupt", {"path": move.file.path, "error": "the file is not there"})
    journaled_move(session, acting, [copy_entity], move, (move.file.size, move.file.content_hash), setting, sleep)


def journaled_move(session: Session, acting: Acting, used: Sequence[Entity], move: Move, expected: tuple[int, str],
                   setting: str, sleep: Callable[[float], None]) -> None:
    """One file, journal first: write the intent and commit it, place the file, mark it done (spec 4.9).

    ``expected`` is the file's size and SHA-256. Placement and removal to the recycle area and restoring from it
    all move a file this way, so recovery (``recovery.py``) settles any of them the same way. Raises ``Failure``.
    """
    move.destination.parent.mkdir(parents=True, exist_ok=True)
    method, remove_source = route(setting, _same_filesystem(move.source, move.destination.parent))
    temp = move.destination.parent / f".{move.destination.name}.{uuid.uuid4().hex[:8]}.part" \
        if method is JournalMethod.COPY else None
    activity = recording.start_move(
        session, acting.actor, through=acting.through, used=used,
        journal=Journal(source_path=str(move.source), destination_path=str(move.destination), method=method,
                        expected_size=expected[0], content_hash=expected[1],
                        temp_path=str(temp) if temp else None))
    session.commit()  # the intent is on disk before the file is touched (spec 4.9)
    failure: Failure | None = None
    for attempt in range(len(BACKOFF) + 1):
        try:
            perform(move, method, remove_source, temp, expected)
            failure = None
            break
        except Failure as known:
            failure = known
            break
        except OSError as error:
            if error.errno in TRANSIENT:
                if attempt < len(BACKOFF):
                    sleep(BACKOFF[attempt])
                    continue
                failure = Failure("ingest_retries_used_up", {"attempts": attempt + 1, "error": str(error)})
            else:
                failure = Failure("ingest_destination_unworkable",
                                  {"path": move.relative, "problem": error.strerror or str(error)})
            break
    if failure is None:
        recording.finish(session, activity, ActivityOutcome.SUCCEEDED)
        return
    recording.finish(session, activity, ActivityOutcome.FAILED,
                     cause=Cause(failure.code, reasons.Outcome.INGESTION_ITEM_FAILED, failure.details))
    session.commit()
    raise failure


# --- an item ---------------------------------------------------------------------------------------------------------


def _fail(session: Session, item: Item, failure: Failure) -> None:
    item.state = ItemState.FAILED.value
    item.reason_code = failure.code
    item.reason_details = reasons.record(failure.code, reasons.Outcome.INGESTION_ITEM_FAILED, failure.details)
    item.updated_at = _now()
    if item.copy_id and (copy := session.get(Copy, item.copy_id)) is not None:
        copy.state = "failed"
    session.flush()


def _write_sidecars(session: Session, item: Item, copy: Copy, folder: Path, evidence: Evidence, moves: list[Move]
                    ) -> None:
    """metadata.opf from what the library holds, and cover.jpg from the book's own cover. Never replaces a file."""
    media = item.media
    primary = next((entry for entry in media.series_memberships if entry.is_primary), None)
    series = (primary.series.name, primary.position) if primary else None
    targets: list[tuple[str, bytes]] = [("metadata.opf", sidecars.opf_bytes(media, copy, evidence, series))]
    placed = {move.relative.casefold() for move in moves}
    if not any(name in placed for name in COVER_NAMES) and item.format == "epub":
        epub = next((move for move in moves if move.relative.lower().endswith(".epub")), None)
        found = sidecars.cover_from_epub(epub.destination) if epub else None
        if found:
            targets.append((f"cover.{found[1]}", found[0]))
    for name, data in targets:
        target = folder / name
        if target.exists():
            continue
        temp = folder / f".{name}.{uuid.uuid4().hex[:8]}.part"
        temp.write_bytes(data)
        os.rename(temp, target)


def organize_item(session: Session, acting: Acting, item: Item, *,
                  sleep: Callable[[float], None] = time.sleep) -> Item:
    """Place one identified item. An item in any other state is left alone."""
    if item.state != ItemState.IDENTIFIED.value or item.media_id is None:
        return item
    root = roots.root_for(session, MediaKind(item.kind))
    evidence = Evidence.from_json(item.evidence or {})
    if root is None:
        _fail(session, item, Failure("ingest_destination_unworkable", {"path": item.label,
                                                                       "problem": "its kind has no root folder"}))
        return item
    earlier = session.get(Copy, item.copy_id) if item.copy_id else None
    try:
        laid = plan(session, item, root, evidence, root / earlier.folder if earlier and earlier.folder else None)
    except Collision as collision:
        item.state = ItemState.IN_REVIEW.value
        item.reason_code = "review_name_collision"
        item.reason_details = reasons.record("review_name_collision", reasons.Outcome.IN_REVIEW,
                                             {"label": item.label, "folder": collision.folder})
        item.updated_at = _now()
        session.flush()
        return item

    item.state = ItemState.ORGANIZING.value
    item.attempts += 1
    media = item.media
    copy = session.get(Copy, item.copy_id) if item.copy_id else None
    if copy is None:
        copy = Copy(media_id=media.id, format=item.format, state="organizing", folder=laid.relative_folder,
                    source=item.arrival.source, added_at=_now())
        session.add(copy)
        session.flush()
        item.copy_id = copy.id
    else:
        copy.folder, copy.state = laid.relative_folder, "organizing"
    copy.edition_identifier = (evidence.isbns or evidence.asins or [None])[0]
    copy.publisher, copy.year = evidence.publisher, evidence.year
    copy.narrator = evidence.narrators[0] if evidence.narrators else None
    copy.runtime_seconds = evidence.duration_seconds
    _, [copy_entity] = recording.record(
        session, ActivityKind.ITEM_TRANSITION, acting.actor, through=acting.through,
        outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.COPY, subject_id=str(copy.id),
                             attributes={"media": media.id, "format": copy.format, "item": item.id,
                                         "state": "organizing"})])
    setting = str(settings.get(session, "placement_upload"))
    try:
        laid.folder.mkdir(parents=True, exist_ok=True)
        for move in laid.moves:
            move_one(session, acting, copy_entity, move, setting, sleep)
        _write_sidecars(session, item, copy, laid.folder, evidence, laid.moves)
    except Failure as failure:
        _fail(session, item, failure)
        return item
    except OSError as error:
        _fail(session, item, Failure("ingest_destination_unworkable",
                                     {"path": laid.relative_folder, "problem": error.strerror or str(error)}))
        return item
    for number, move in enumerate((m for m in laid.moves if m.file.role == FileRole.PART.value), start=1):
        session.add(Part(copy_id=copy.id, position=number, path=move.relative, size=move.file.size,
                         duration_seconds=None, content_hash=move.file.content_hash))
    copy.state = "organized"
    item.state = ItemState.ORGANIZED.value
    item.reason_code = item.reason_details = None
    item.updated_at = _now()
    recording.record(session, ActivityKind.ITEM_TRANSITION, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, used=[copy_entity])
    session.flush()
    return item


def organize_arrival(session: Session, acting: Acting, arrival, *,
                     sleep: Callable[[float], None] = time.sleep) -> list[Item]:
    """Place every identified item of an arrival, one after another (one move worker, spec 4.8)."""
    return [organize_item(session, acting, item, sleep=sleep) for item in arrival.items
            if item.state == ItemState.IDENTIFIED.value]


__all__ = ["BACKOFF", "Collision", "Failure", "Move", "Plan", "copy_into_place", "journaled_move", "organize_arrival",
           "organize_item", "perform", "plan", "route", "values_of"]
