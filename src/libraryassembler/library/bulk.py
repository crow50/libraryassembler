"""The bulk preview: put held copies where the layout template says they go (slice 11, #265, spec 4.12).

Files already in the library are never moved by a new template or an edit of a title, author or series: they wait for
this. A **job** is asked for (an admin changed a kind's layout, or pressed Rename and organize on a book, a series or
an author) and goes through four steps, each a few seconds of the worker's time so a big library never holds
anything up:

1. **Planning.** The worker works out, a batch of copies at a time, where each copy would go, and keeps one row for each
   copy that would move (and for a copy that cannot: its folder is not where the library thinks it is). Copies already
   in place are only counted. The new place is the template's, with a sibling suffix (narrator, year, format) when
   another copy would take the same folder, exactly as placement does it. Nothing moves.
2. **The preview.** An admin sees warnings first, the counts, the groups (the author folder) that can be left out,
   and the rows a page at a time (a page is an index range read, so it is as quick for a hundred thousand rows as
   for ten).
3. **Running.** Once confirmed, each row's files move **journaled** (the intent is committed before the file is touched,
   as for placement, so a restart settles a half-made move). A row whose copy moved since the preview, or whose new
   folder is taken, is skipped and says why. Empty folders are tidied.
4. **Undo.** The whole batch can be taken back from the job's page: every moved copy goes back where it was.

Every move is on the provenance spine, and the job is recorded as one activity at each end.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from ..ingestion import organize, recycle, undo
from ..members.roles import Area, require
from ..members.service import Acting
from ..provenance import recording
from ..provenance.vocabulary import ActivityKind, ActivityOutcome
from ..refusal import Refusal
from . import layout, roots
from .bulk_models import BulkJob, BulkRow
from .kinds import MediaKind
from .models import Copy, Media

#: Copies looked at in one planning step.
BATCH = 2000
#: How long a running step may take before it yields to the rest of the worker's round.
BUDGET_SECONDS = 15.0
PAGE_SIZE = 50
LIVE = ("planning", "ready", "running", "undoing")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _admin(acting: Acting) -> None:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)


# --- asking for a job -----------------------------------------------------------------------------------------------


def start(session: Session, acting: Acting, *, title: str, copy_ids: list[int] | None = None) -> BulkJob:
    """Ask for a preview of putting held copies where the layout says. ``copy_ids`` limits it to those copies; none
    means every held copy. Admins only; nothing moves."""
    _admin(acting)
    now = _now()
    statement = select(func.count()).select_from(Copy).where(Copy.state == "organized", Copy.folder.is_not(None))
    if copy_ids is not None:
        statement = statement.where(Copy.id.in_(copy_ids))
    scope = {"copy_ids": copy_ids} if copy_ids is not None else {"all": True}
    job = BulkJob(kind="rename", state="planning", title=title[:300], scope=scope,
                  created_by=acting.actor.responsible.name, created_at=now, updated_at=now,
                  total=session.scalar(statement) or 0)
    session.add(job)
    session.flush()
    recording.record(session, ActivityKind.BULK_JOB, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=now)
    return job


def start_for_media(session: Session, acting: Acting, media_ids: list[int], title: str) -> BulkJob:
    """The held copies of these media (a book, a series or an author's books)."""
    ids = list(session.scalars(select(Copy.id).where(Copy.media_id.in_(media_ids), Copy.state == "organized",
                                                     Copy.folder.is_not(None)).order_by(Copy.id)))
    return start(session, acting, title=title, copy_ids=ids)


def start_for(session: Session, acting: Acting, *, media_id: int | None = None, series_id: int | None = None,
              author: str | None = None) -> BulkJob:
    """Rename and organize one book, one series or one author's books (the page's buttons)."""
    from . import authors as authors_service
    from . import media as media_service
    from . import series as series_service

    if media_id is not None:
        media = media_service.get(session, media_id)
        return start_for_media(session, acting, [media.id], f"“{media.title}”")
    if series_id is not None:
        found = series_service.get(session, series_id)
        return start_for_media(session, acting, [entry.media_id for entry in found.memberships],
                               f"The series “{found.name}”")
    if author:
        ids = [media.id for media in authors_service.works_of(session, author).works]
        return start_for_media(session, acting, ids, f"Books by {author}")
    raise Refusal("bulk_job_not_found", {"job_id": 0})


def layout_changed(session: Session, acting: Acting, changed: list[str]) -> BulkJob | None:
    """Called after settings changed: a new layout template starts a preview of every held copy of that kind."""
    kinds = [kind for kind in MediaKind if roots.layout_key(kind) in changed]
    if not kinds:
        return None
    held = list(session.scalars(select(Copy.id).join(Media, Media.id == Copy.media_id).where(
        Copy.state == "organized", Copy.folder.is_not(None), Media.kind.in_([kind.value for kind in kinds]))
        .order_by(Copy.id)))
    if not held:
        return None
    names = " and ".join(kind.noun + "s" for kind in kinds)
    return start(session, acting, title=f"Every held {names}, for the new layout", copy_ids=held)


# --- planning -------------------------------------------------------------------------------------------------------


def _values(media: Media, copy: Copy) -> dict[str, str]:
    primary = next((entry for entry in media.series_memberships if entry.is_primary), None)
    asin = next((item.value for item in media.identifiers if item.scheme == "asin"), "")
    isbn = next((item.value for item in media.identifiers if item.scheme == "isbn"), "")
    return {"Author": layout.author_folder(media.author_names), "Title": media.title,
            "Series": primary.series.name if primary else "",
            "SeriesPosition": layout.padded(primary.position if primary else None),
            "Year": str(copy.year or ""), "Narrator": copy.narrator or "", "ASIN": asin, "ISBN": isbn,
            "Format": copy.format}


def new_folder(session: Session, media: Media, copy: Copy, taken: dict[str, set[str]]) -> str | None:
    """Where this copy goes: the template's folder, told apart from another copy that would take the same one by
    narrator, year and format. ``taken`` maps a parent folder (lower case) to the names other copies hold in it.
    ``None`` when every name is taken."""
    kind = MediaKind(media.kind)
    components = layout.render(roots.layout_for(session, kind), _values(media, copy))
    parent_key = "/".join(components[:-1]).casefold()
    base = components[-1]
    values = _values(media, copy)
    names = [base, *layout.sibling_names(base, narrator=values["Narrator"], year=values["Year"],
                                         format=values["Format"])]
    own = (copy.folder or "").casefold()
    used = taken.get(parent_key, set())
    # Already in a place the template would give it (a sibling suffix included): leave it alone.
    for name in names:
        candidate = "/".join([*components[:-1], name])
        if candidate.casefold() == own:
            return candidate
    chosen = layout.free_name(names, used)
    return "/".join([*components[:-1], chosen]) if chosen else None


def _occupied(session: Session) -> dict[str, set[str]]:
    """Every folder a held copy is in now, by parent folder (lower case): what a new place must not take."""
    taken: dict[str, set[str]] = {}
    for folder in session.scalars(select(Copy.folder).where(Copy.state == "organized", Copy.folder.is_not(None))):
        parent, _, name = folder.rpartition("/")
        taken.setdefault(parent.casefold(), set()).add(name.casefold())
    return taken


def plan_step(session: Session, job: BulkJob, *, batch: int = BATCH, now: datetime | None = None) -> bool:
    """Plan the next batch of the job's copies. ``True`` when the preview is complete (the job is ``ready``)."""
    when = now or _now()
    statement = (select(Copy).where(Copy.state == "organized", Copy.folder.is_not(None), Copy.id > job.cursor)
                 .options(selectinload(Copy.media).selectinload(Media.series_memberships),
                          selectinload(Copy.media).selectinload(Media.identifiers)).order_by(Copy.id).limit(batch))
    if "copy_ids" in job.scope:
        statement = statement.where(Copy.id.in_(job.scope["copy_ids"]))
    copies = list(session.scalars(statement))
    taken = _occupied(session)
    planned = {key: set(value) for key, value in taken.items()}
    rows = []
    for copy in copies:
        media = copy.media
        job.cursor, job.seen = copy.id, job.seen + 1
        folder = new_folder(session, media, copy, planned)
        root = roots.root_for(session, MediaKind(media.kind))
        if folder is None:
            job.warned += 1
            rows.append(dict(job_id=job.id, copy_id=copy.id, media_id=media.id, title=media.title[:300],
                             group_name="", old_path=copy.folder, new_path=copy.folder, status="warning",
                             note="Every name the layout could give it is taken.", excluded=False))
            continue
        if folder == copy.folder:
            job.unchanged += 1
            continue
        parent, _, name = folder.rpartition("/")
        planned.setdefault(parent.casefold(), set()).add(name.casefold())
        missing = root is None or not (root / copy.folder).is_dir()
        if missing:
            job.warned += 1
        else:
            job.to_move += 1
        rows.append(dict(job_id=job.id, copy_id=copy.id, media_id=media.id, title=media.title[:300],
                         group_name=folder.split("/")[0][:200], old_path=copy.folder, new_path=folder,
                         status="warning" if missing else "planned",
                         note="Its folder is not where the library thinks it is, so it cannot be moved."
                         if missing else None, excluded=False))
    if rows:
        session.bulk_insert_mappings(BulkRow, rows)
    job.updated_at = when
    if len(copies) < batch:
        job.state = "ready"
        session.flush()
        return True
    session.flush()
    return False


# --- confirming, running, taking back ---------------------------------------------------------------------------------


def get(session: Session, job_id: int) -> BulkJob:
    found = session.get(BulkJob, job_id)
    if found is None:
        raise Refusal("bulk_job_not_found", {"job_id": job_id})
    return found


def confirm(session: Session, acting: Acting, job_id: int, leave_out: list[str] | None = None) -> BulkJob:
    """An admin confirms the preview: the rows of the groups left out are not moved, the rest are. Refused
    (``bulk_job_not_ready``) unless the preview is complete, so nothing moves from a half-built plan."""
    _admin(acting)
    job = get(session, job_id)
    if job.state != "ready":
        raise Refusal("bulk_job_not_ready", {"job_id": job.id, "state": job.state})
    now = _now()
    if leave_out:
        session.execute(update(BulkRow).where(BulkRow.job_id == job.id, BulkRow.group_name.in_(leave_out))
                        .values(excluded=True))
    left = session.scalar(select(func.count()).select_from(BulkRow).where(
        BulkRow.job_id == job.id, BulkRow.status == "planned", BulkRow.excluded.is_(False))) or 0
    job.state, job.confirmed_at, job.updated_at = "running", now, now
    job.to_move = left
    recording.record(session, ActivityKind.BULK_JOB, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=now)
    session.flush()
    return job


def cancel(session: Session, acting: Acting, job_id: int) -> BulkJob:
    """Throw away a preview before it runs."""
    _admin(acting)
    job = get(session, job_id)
    if job.state not in ("planning", "ready"):
        raise Refusal("bulk_job_not_ready", {"job_id": job.id, "state": job.state})
    job.state, job.finished_at, job.updated_at = "cancelled", _now(), _now()
    session.flush()
    return job


def request_undo(session: Session, acting: Acting, job_id: int) -> BulkJob:
    """Take the whole batch back: every copy it moved goes where it was."""
    _admin(acting)
    job = get(session, job_id)
    if job.state != "done":
        raise Refusal("bulk_nothing_to_undo", {"job_id": job.id})
    job.state, job.updated_at = "undoing", _now()
    session.flush()
    return job


def _held_files(session: Session, copy: Copy, source: Path) -> list[Path]:
    """Every file under a copy's folder, as paths relative to it: the book's files, the sidecars the library wrote and
    anything the household put there, which belongs with the book."""
    return sorted(path.relative_to(source) for path in source.rglob("*") if path.is_file() and not path.is_symlink())


def _carry(session: Session, acting: Acting, copy: Copy, source: Path, target: Path, renames: dict[str, str]) -> None:
    """Move every file of a copy from ``source`` to ``target``, journaled, one after another."""
    entity = undo._copy_entity(session, copy)
    used = [entity] if entity is not None else []
    for relative in _held_files(session, copy, source):
        destination = renames.get(str(relative), str(relative))
        src, dst = source / relative, target / destination
        if dst.exists():
            raise organize.Failure("ingest_destination_unworkable",
                                   {"path": str(dst), "problem": "it is already there"})
        size, digest = organize._sha256(src)
        organize.journaled_move(session, acting, used, organize.Move(None, src, dst, destination), (size, digest),
                                "move", lambda seconds: None)


def _part_renames(media: Media, copy: Copy) -> dict[str, str]:
    """An ebook's file is named for its title and author, so a changed title renames it too; audiobook parts keep
    their names."""
    if media.kind != MediaKind.BOOK.value:
        return {}
    author = layout.author_folder(media.author_names)
    renames = {}
    for part in copy.parts:
        extension = part.path.rsplit(".", 1)[-1] if "." in part.path else copy.format
        renames[part.path] = layout.file_name(media.title, author, extension)
    return renames


def _move_row(session: Session, acting: Acting, row: BulkRow, *, back: bool = False) -> None:
    copy = session.get(Copy, row.copy_id)
    if copy is None:
        row.status, row.note = "skipped", "The copy is gone."
        return
    media = session.get(Media, copy.media_id)
    root = roots.root_for(session, MediaKind(media.kind))
    want_from, want_to = (row.new_path, row.old_path) if back else (row.old_path, row.new_path)
    if root is None or copy.folder != want_from:
        row.status, row.note = "skipped", "It was moved since the preview, so it was left alone."
        return
    source, target = root / want_from, root / want_to
    if not source.is_dir():
        row.status, row.note = "skipped", "Its folder is not there."
        return
    if target.exists() and any(target.iterdir()):
        row.status, row.note = "skipped", "The folder it would go to is taken."
        return
    renames = {new: old for old, new in (row.renames or {}).items()} if back else _part_renames(media, copy)
    try:
        _carry(session, acting, copy, source, target, renames)
    except organize.Failure as failure:
        row.status, row.note = "skipped", str(failure.details.get("problem") or failure.code)[:300]
        return
    except OSError as error:
        row.status, row.note = "skipped", (error.strerror or str(error))[:300]
        return
    recycle._tidy_up(root, source)
    copy.folder = want_to
    for part in copy.parts:
        part.path = renames.get(part.path, part.path)
    row.renames = None if back else renames
    row.status, row.note = ("undone" if back else "moved"), None


def run_step(session: Session, acting: Acting, job: BulkJob, *, budget: float = BUDGET_SECONDS) -> bool:
    """Move (or, for an undo, move back) rows until the time budget is spent. ``True`` when the job is finished."""
    back = job.state == "undoing"
    wanted = "moved" if back else "planned"
    deadline = time.monotonic() + budget
    while time.monotonic() < deadline:
        statement = select(BulkRow).where(BulkRow.job_id == job.id, BulkRow.status == wanted).order_by(
            BulkRow.id.desc() if back else BulkRow.id).limit(20)
        if not back:
            statement = statement.where(BulkRow.excluded.is_(False))
        rows = list(session.scalars(statement))
        if not rows:
            break
        for row in rows:
            _move_row(session, acting, row, back=back)
            session.commit()
            if row.status == "moved":
                job.moved += 1
            elif row.status == "undone":
                job.moved -= 1
            else:
                job.skipped += 1
        job.updated_at = _now()
        session.flush()
    remaining = session.scalar(select(func.count()).select_from(BulkRow).where(
        BulkRow.job_id == job.id, BulkRow.status == wanted, *([] if back else [BulkRow.excluded.is_(False)]))) or 0
    if remaining:
        return False
    job.state, job.finished_at = ("undone" if back else "done"), _now()
    recording.record(session, ActivityKind.BULK_JOB, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=job.finished_at)
    session.flush()
    return True


def tick(session: Session, acting: Acting, now: datetime | None = None) -> int:
    """The worker's share: step the job that is running or being undone, else plan the oldest job that is planning."""
    when = now or _now()
    job = session.scalar(select(BulkJob).where(BulkJob.state.in_(("running", "undoing"))).order_by(BulkJob.id))
    if job is not None:
        run_step(session, acting, job)
        return 1
    job = session.scalar(select(BulkJob).where(BulkJob.state == "planning").order_by(BulkJob.id))
    if job is not None:
        plan_step(session, job, now=when)
        return 1
    return 0


# --- reading --------------------------------------------------------------------------------------------------------


def jobs(session: Session, limit: int = 20) -> list[BulkJob]:
    return list(session.scalars(select(BulkJob).order_by(BulkJob.id.desc()).limit(limit)))


def rows_page(session: Session, job_id: int, *, status: str | None = None, group: str | None = None,
              after: int = 0, limit: int = PAGE_SIZE) -> list[BulkRow]:
    """A page of rows in order, from the one after ``after``: an index range, quick at any size."""
    statement = select(BulkRow).where(BulkRow.job_id == job_id, BulkRow.id > after).order_by(BulkRow.id).limit(limit)
    if status:
        statement = statement.where(BulkRow.status == status)
    if group is not None:
        statement = statement.where(BulkRow.group_name == group)
    return list(session.scalars(statement))


def groups(session: Session, job_id: int) -> list[tuple[str, int]]:
    """The groups a preview can leave out, with how many copies each would move, biggest first."""
    found = session.execute(select(BulkRow.group_name, func.count()).where(
        BulkRow.job_id == job_id, BulkRow.status == "planned").group_by(BulkRow.group_name)
        .order_by(func.count().desc(), BulkRow.group_name).limit(500)).all()
    return [(name, count) for name, count in found]


def warnings(session: Session, job_id: int, limit: int = 20) -> list[BulkRow]:
    return rows_page(session, job_id, status="warning", limit=limit)


__all__ = ["BATCH", "BUDGET_SECONDS", "PAGE_SIZE", "cancel", "confirm", "get", "groups", "jobs", "layout_changed",
           "new_folder", "plan_step", "request_undo", "rows_page", "run_step", "start", "start_for", "start_for_media",
           "tick", "warnings"]
