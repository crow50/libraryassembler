"""Receive an upload: keep it, hash it, split it into copies (spec 4.8, #144).

The files are written into a new folder in the kind's working folder (``{root}/.libraryassembler/uploads/<arrival>/``),
hashed with SHA-256 as they are written, and split into items by ``split``. Nothing is organized here: an arrival
waits where it landed until it is identified and placed (#145, #146).

An upload is refused at the door, before anything is kept, when the kind has no root, nothing usable was sent, a name
is unsafe, a format is not on the kind's list or a file is too big. Whatever was written is removed again, since a
refusal's database work is committed.
"""
from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import unicodedata
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import reasons
from ..api.paging import paginate
from ..api.schemas import PageParams
from ..library import media as media_service
from ..library import prerequisites, roots
from ..library.models import Copy, Part
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from ..settings import service as settings
from . import split as splitting
from .models import Arrival, FileRole, Item, ItemFile, ItemState, Source

CHUNK = 1024 * 1024
#: The longest a file or folder name may be, in bytes (spec section 8: path component cap).
NAME_BYTES = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_HARDLINK_FALLBACK = frozenset({
    errno.EXDEV, errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK,
})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clean_path(name: str) -> str:
    """A name from the browser as a safe relative path with "/" between its parts, or ``Refusal``.

    Folders in the name are kept (a folder upload sends them), but nothing that climbs out, hides, or the filesystem
    would refuse: no ``..``, no leading dot, no control characters, no component over 200 bytes.
    """
    text = unicodedata.normalize("NFC", name or "").replace("\\", "/")

    def refuse(problem: str) -> Refusal:
        return Refusal("upload_name_invalid", {"name": (text or "(blank)")[:80], "problem": problem})

    if _CONTROL.search(text):
        raise refuse("has a character that cannot be in a file name")
    parts = [part.strip() for part in text.split("/")]
    if parts and parts[0] == "":
        raise refuse("starts with a slash")
    if not parts or any(part == "" for part in parts):
        raise refuse("is empty or has an empty folder in it")
    for part in parts:
        if part in (".", "..") or part.startswith("."):
            raise refuse("has a folder or file name that starts with a dot")
        if len(part.encode("utf-8")) > NAME_BYTES:
            raise refuse(f"has a part longer than {NAME_BYTES} bytes")
        if part.endswith("."):
            raise refuse("has a part that ends with a dot")
    return "/".join(parts)


def _write(stream: BinaryIO, target: Path, limit: int, shown: str) -> tuple[int, str]:
    """Copy a stream to ``target`` hashing it as it goes. ``Refusal`` (``upload_file_too_big``) past the limit."""
    digest, size = hashlib.sha256(), 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as out:
        while chunk := stream.read(CHUNK):
            size += len(chunk)
            if size > limit:
                raise Refusal("upload_file_too_big", {"path": shown, "maximum": limit})
            digest.update(chunk)
            out.write(chunk)
    return size, digest.hexdigest()


def _hash_file(path: Path, limit: int, shown: str) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            size += len(chunk)
            if size > limit:
                raise Refusal("upload_file_too_big", {"path": shown, "maximum": limit})
            digest.update(chunk)
    return size, digest.hexdigest()


def _store(source: BinaryIO | Path, target: Path, limit: int, shown: str) -> tuple[int, str]:
    """Place ``source`` at ``target`` and return ``(size, sha256)``.

    A ``Path`` is hardlinked when possible so a seeding torrent keeps one copy on disk (#294); cross-device or
    permission-restricted links fall back to copying. Streams are copied directly.
    """
    if isinstance(source, Path):
        if source.stat().st_size > limit:
            raise Refusal("upload_file_too_big", {"path": shown, "maximum": limit})
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source, target)
        except OSError as error:
            if error.errno not in _HARDLINK_FALLBACK:
                raise
            with source.open("rb") as stream:
                return _write(stream, target, limit, shown)
        return _hash_file(target, limit, shown)
    return _write(source, target, limit, shown)


def _record_reason(item: Item, code: str, details: dict) -> None:
    item.state = ItemState.IN_REVIEW.value
    item.reason_code = code
    item.reason_details = reasons.record(code, reasons.Outcome.IN_REVIEW, details)


def _held_duplicate(session: Session, hashes: set[str]) -> Copy | None:
    """The held copy whose parts are exactly these hashes, if there is one."""
    if not hashes:
        return None
    candidates = session.scalars(select(Part.copy_id).where(Part.content_hash.in_(hashes)).distinct()).all()
    for copy_id in candidates:
        held = {part.content_hash for part in session.scalars(select(Part).where(Part.copy_id == copy_id))}
        if held == hashes:
            return session.get(Copy, copy_id)
    return None


def receive_upload(session: Session, acting: Acting, kind: str, files: Iterable[tuple[str, BinaryIO]]) -> Arrival:
    """Keep a browser upload and split it into items. See the module note for what is refused and when."""
    return receive(session, acting, kind, files)


def receive(session: Session, acting: Acting, kind: str, files: Iterable[tuple[str, BinaryIO | Path]], *,
            source: Source = Source.UPLOAD, folder: str = "uploads", limits: bool = True) -> Arrival:
    """Keep files that reached the library from ``source`` in the kind's working folder (``folder`` under it).

    ``limits`` applies the browser upload's file count and size; the drop folder is the route for what exceeds them.
    """
    chosen = media_service.clean_kind(kind)
    prerequisites.require_root(session, chosen)
    incoming = list(files)
    maximum_files = int(settings.get(session, "upload_max_files")) if limits else len(incoming)
    limit = int(float(settings.get(session, "upload_max_file_gb")) * 1024 ** 3) if limits else 1 << 62
    if not incoming:
        raise Refusal("upload_nothing")
    if len(incoming) > maximum_files:
        raise Refusal("upload_too_many_files", {"count": len(incoming), "maximum": maximum_files})
    formats = roots.formats_for(session, chosen)
    allowed = set(formats) | splitting.EXTRA_FORMATS | splitting.EVIDENCE_FORMATS
    names: list[str] = []
    for raw, _ in incoming:
        path = clean_path(raw)
        if path.casefold() in {name.casefold() for name in names}:
            raise Refusal("upload_name_invalid", {"name": path[:80], "problem": "was chosen twice"})
        extension = splitting.extension(path)
        if extension not in allowed:
            raise Refusal("upload_format_not_listed", {
                "path": path, "extension": extension or "(none)", "kind": chosen.label.lower(), "formats": formats})
        names.append(path)
    if not any(splitting.extension(name) in formats for name in names):
        raise Refusal("upload_no_parts", {"kind": chosen.label.lower(), "formats": formats})

    uploads = roots.working_folder(roots.root_for(session, chosen)) / folder
    staging = uploads / f".incoming-{uuid.uuid4().hex}"
    stored: dict[str, tuple[int, str]] = {}
    try:
        for path, (_, source_item) in zip(names, incoming):
            stored[path] = _store(source_item, staging / path, limit, path)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    now = _now()
    arrival = Arrival(kind=chosen.value, source=source.value, origin="", created_at=now)
    session.add(arrival)
    session.flush()
    origin = uploads / str(arrival.id)
    try:
        staging.rename(origin)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)
        session.delete(arrival)
        session.flush()
        raise
    arrival.origin = str(origin)

    for group in splitting.split(chosen, names, formats):
        item = Item(arrival_id=arrival.id, kind=chosen.value, state=ItemState.QUEUED.value, label=group.label[:300],
                    format=group.format, attempts=0, created_at=now, updated_at=now)
        session.add(item)
        session.flush()
        for position, (path, role) in enumerate(group.files, start=1):
            size, digest = stored[path]
            session.add(ItemFile(item_id=item.id, position=position, role=role.value, path=path, size=size,
                                 content_hash=digest))
        session.flush()
        part_hashes = {stored[path][1] for path, role in group.files if role is FileRole.PART}
        held = _held_duplicate(session, part_hashes)
        if group.ambiguous:
            _record_reason(item, "review_ambiguous_split", {"label": group.label, "problem": group.ambiguous})
        elif held is not None:
            _record_reason(item, "review_exact_duplicate", {"title": held.media.title, "copy_id": held.id})
    session.flush()

    activity, _ = recording.record(
        session, ActivityKind.ARRIVAL, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.PART, subject_id=digest, attributes={"path": path, "size": size})
                   for path, (size, digest) in stored.items()], now=now)
    arrival.activity_id = activity.id
    session.flush()
    return arrival


# --- reads ---------------------------------------------------------------------------------------------------------


def get(session: Session, arrival_id: int) -> Arrival:
    arrival = session.get(Arrival, arrival_id)
    if arrival is None:
        raise Refusal("arrival_not_found", {"arrival_id": arrival_id})
    return arrival


def waiting(session: Session) -> list[Item]:
    """Items that need a person: in review or failed, newest first. They come first on the Activity page."""
    return list(session.scalars(
        select(Item).where(Item.state.in_([ItemState.IN_REVIEW.value, ItemState.FAILED.value]))
        .options(selectinload(Item.files), selectinload(Item.arrival)).order_by(Item.id.desc())))


def recent(session: Session, params: PageParams | None = None) -> tuple[list[Arrival], str | None]:
    """Arrivals, newest first, a page at a time."""
    rows, cursor = paginate(session, select(Arrival.id), [Arrival.id], params or PageParams(), descending=True)
    ids = [row.id for row in rows]
    loaded = {arrival.id: arrival for arrival in session.scalars(
        select(Arrival).where(Arrival.id.in_(ids)).options(selectinload(Arrival.items).selectinload(Item.files)))}
    return [loaded[arrival_id] for arrival_id in ids], cursor


def reason_sentence(item: Item) -> str | None:
    return reasons.sentence(item.reason_code, item.reason_details or {}) if item.reason_code else None


def is_complete(arrival: Arrival) -> bool:
    """Every item is organized (or was, and its copy has been removed), in review or failed (spec 4.8)."""
    done = {ItemState.ORGANIZED.value, ItemState.REMOVED.value, ItemState.IN_REVIEW.value, ItemState.FAILED.value,
            ItemState.UNIDENTIFIED.value}
    return bool(arrival.items) and all(item.state in done for item in arrival.items)


__all__ = ["clean_path", "receive", "get", "is_complete", "reason_sentence", "receive_upload", "recent", "waiting"]
