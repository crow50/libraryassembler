# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""The bulk preview (#265, slice 11): changing a layout or a title leaves held copies where they are until a job works out
where each would go, an admin sees warnings and counts and leaves groups out, confirms, the moves are journaled and the
whole batch can be taken back. A big library builds its preview a batch at a time and pages quickly."""
from __future__ import annotations

import os
import time

import pytest
from libraryassembler.library import bulk, fields, roots
from libraryassembler.library import media as media_service
from libraryassembler.library.bulk_models import BulkJob, BulkRow
from libraryassembler.library.models import Copy, Media, Part
from libraryassembler.library.kinds import MediaKind
from libraryassembler.provenance import Activity
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

from test_identification import epub
from test_placement import ADMIN, KINGS, SAM, SANDERSON, arrive, tree
from test_recycle import library
from test_undo import library_file, placed_book


def finish_planning(session, job):
    while not bulk.plan_step(session, job):
        pass
    return job


def run_to_the_end(session, job, acting=ADMIN):
    for _ in range(50):
        if bulk.run_step(session, acting, job):
            return job
    raise AssertionError("the job did not finish")


def new_layout(session, template):
    settings.change(session, ADMIN, {"books_layout": template})


# --- planning ------------------------------------------------------------------------------------------------------------


def test_changing_a_layout_starts_a_preview_and_moves_nothing(library):
    app, session, tmp = library
    placed_book(session, tmp)
    before = tree(tmp / "books")

    changed = settings.change(session, ADMIN, {"books_layout": "{Title} by {Author}"})
    job = bulk.layout_changed(session, ADMIN, changed)

    assert job is not None and (job.state, job.total) == ("planning", 1)
    assert tree(tmp / "books") == before  # nothing moved
    assert bulk.layout_changed(session, ADMIN, ["something_else"]) is None


def test_the_preview_says_where_each_copy_would_go_and_counts_what_is_already_in_place(library):
    app, session, tmp = library
    _, item = placed_book(session, tmp)
    other = arrive(session, "book", {"d.epub": epub("Dune", ("Frank Herbert",))}).items[0]
    new_layout(session, "{Title}")
    job = bulk.start(session, ADMIN, title="all")

    finish_planning(session, job)

    rows = {row.title: row for row in bulk.rows_page(session, job.id)}
    assert job.state == "ready" and (job.seen, job.to_move, job.unchanged) == (2, 2, 0)
    assert rows[KINGS].old_path == f"{SANDERSON}/{KINGS}" and rows[KINGS].new_path == KINGS
    assert rows["Dune"].group_name == "Dune" and rows["Dune"].status == "planned"
    new_layout(session, "{Author}/{Title}")  # back to what they are: nothing would move
    again = finish_planning(session, bulk.start(session, ADMIN, title="again"))
    assert (again.to_move, again.unchanged) == (0, 2)


def test_two_copies_that_would_take_one_folder_are_told_apart_and_a_missing_folder_is_a_warning(library):
    app, session, tmp = library
    _, first = placed_book(session, tmp)
    second = arrive(session, "book", {"two.epub": epub("Dune", ("Frank Herbert",))}).items[0]
    gone = arrive(session, "book", {"three.epub": epub("Dune Messiah", ("Frank Herbert",))}).items[0]
    session.get(Copy, second.copy_id).year = 1965
    new_layout(session, "Library")
    (tmp / "books" / "Frank Herbert" / "Dune Messiah" / "x").mkdir(exist_ok=True) if False else None
    import shutil

    shutil.rmtree(tmp / "books" / "Frank Herbert" / "Dune Messiah")
    job = finish_planning(session, bulk.start(session, ADMIN, title="all"))

    rows = bulk.rows_page(session, job.id)
    planned = sorted(row.new_path for row in rows if row.status == "planned")
    assert len(set(planned)) == len(planned) == 2 and planned[0].startswith("Library")  # told apart
    warned = [row for row in rows if row.status == "warning"]
    assert [row.title for row in warned] == ["Dune Messiah"] and "not where the library thinks" in warned[0].note
    assert (job.to_move, job.warned) == (2, 1) and [row.title for row in bulk.warnings(session, job.id)] == [
        "Dune Messiah"]


# --- confirming and running -----------------------------------------------------------------------------------------


def test_nothing_moves_until_confirmed_and_a_job_still_being_planned_cannot_be_confirmed(library):
    app, session, tmp = library
    placed_book(session, tmp)
    new_layout(session, "{Title}")
    job = bulk.start(session, ADMIN, title="all")

    with pytest.raises(Refusal) as early:
        bulk.confirm(session, ADMIN, job.id)
    finish_planning(session, job)
    assert early.value.code == "bulk_job_not_ready" and library_file(tmp).exists()
    with pytest.raises(Refusal) as member:
        bulk.confirm(session, SAM, job.id)
    assert member.value.code == "role_admin_only" and library_file(tmp).exists()


def test_a_confirmed_job_moves_the_files_journaled_renames_an_ebook_for_its_new_title_and_tidies_up(library):
    app, session, tmp = library
    _, item = placed_book(session, tmp)
    copy = session.get(Copy, item.copy_id)
    fields.edit(session, ADMIN, item.media_id, {"title": "Kings of Light"})  # the files stay until the preview
    assert library_file(tmp).exists() and copy.folder == f"{SANDERSON}/{KINGS}"
    job = finish_planning(session, bulk.start(session, ADMIN, title="all"))
    assert bulk.rows_page(session, job.id)[0].new_path == f"{SANDERSON}/Kings of Light"
    bulk.confirm(session, ADMIN, job.id)

    run_to_the_end(session, job)

    assert (job.state, job.moved, job.skipped) == ("done", 1, 0)
    moved = tmp / "books" / SANDERSON / "Kings of Light" / f"Kings of Light - {SANDERSON}.epub"
    assert moved.is_file() and not (tmp / "books" / SANDERSON / KINGS).exists()
    session.refresh(copy)
    assert copy.folder == f"{SANDERSON}/Kings of Light"
    assert [part.path for part in session.scalars(select(Part).where(Part.copy_id == copy.id))] == [moved.name]
    moves = session.scalar(select(func.count()).select_from(Activity).where(Activity.kind == "move"))
    assert moves >= 2 and session.scalar(select(func.count()).select_from(Activity).where(Activity.kind == "bulk_job"))


def test_the_whole_batch_can_be_taken_back_with_every_file_where_it_was_with_its_old_name(library):
    app, session, tmp = library
    _, item = placed_book(session, tmp)
    before = {path: (tmp / "books" / path).read_bytes() for path in tree(tmp / "books")}
    fields.edit(session, ADMIN, item.media_id, {"title": "Kings of Light"})
    job = finish_planning(session, bulk.start(session, ADMIN, title="all"))
    bulk.confirm(session, ADMIN, job.id)
    run_to_the_end(session, job)

    bulk.request_undo(session, ADMIN, job.id)
    run_to_the_end(session, job)

    assert job.state == "undone" and job.moved == 0
    assert {path: (tmp / "books" / path).read_bytes() for path in tree(tmp / "books")} == before
    assert session.get(Copy, item.copy_id).folder == f"{SANDERSON}/{KINGS}"
    with pytest.raises(Refusal) as nothing:
        bulk.request_undo(session, ADMIN, job.id)
    assert nothing.value.code == "bulk_nothing_to_undo"


def test_a_group_left_out_stays_where_it_is_and_a_copy_moved_since_the_preview_is_left_alone(library):
    app, session, tmp = library
    placed_book(session, tmp)
    arrive(session, "book", {"d.epub": epub("Dune", ("Frank Herbert",))})
    new_layout(session, "{Title}")
    job = finish_planning(session, bulk.start(session, ADMIN, title="all"))
    assert sorted(name for name, _ in bulk.groups(session, job.id)) == ["Dune", KINGS]
    stale = session.scalar(select(BulkRow).where(BulkRow.job_id == job.id, BulkRow.title == "Dune"))
    session.get(Copy, stale.copy_id).folder = "Elsewhere/Dune"  # something else moved it since the preview
    bulk.confirm(session, ADMIN, job.id, [KINGS])

    run_to_the_end(session, job)

    assert (tmp / "books" / SANDERSON / KINGS).is_dir() and not (tmp / "books" / KINGS).exists()  # left out
    assert (job.moved, job.skipped) == (0, 1) and "moved since the preview" in stale.note


def test_a_series_a_book_and_an_author_each_start_their_own_preview(library):
    app, session, tmp = library
    _, item = placed_book(session, tmp)
    from libraryassembler.library import series as series_service

    series = series_service.link(session, ADMIN, item.media_id, "Stormlight", position=1).series
    session.flush()

    by_media = bulk.start_for(session, ADMIN, media_id=item.media_id)
    by_series = bulk.start_for(session, ADMIN, series_id=series.id)
    by_author = bulk.start_for(session, ADMIN, author=SANDERSON)

    assert [job.total for job in (by_media, by_series, by_author)] == [1, 1, 1]
    assert by_series.title == "The series “Stormlight”"


# --- a big library ---------------------------------------------------------------------------------------------------


def test_a_big_library_builds_a_preview_in_batches_and_every_page_loads_fast(library):
    app, session, tmp = library
    # 100,000 is the target (it passed in 143 s when run by hand: LA_BULK_SCALE=100000); the suite runs 20,000.
    total = int(os.environ.get("LA_BULK_SCALE", "20000"))
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    session.bulk_insert_mappings(Media, [dict(kind="book", title=f"Book {n}", title_key=f"book {n}",
                                              authors=f"Author {n % 500}", wanted=False, unverified=False,
                                              created_at=now) for n in range(1, total + 1)])
    session.flush()
    session.bulk_insert_mappings(Copy, [dict(media_id=n, format="epub", folder=f"Author {n % 500}/Book {n}",
                                             state="organized", added_at=now) for n in range(1, total + 1)])
    session.flush()
    settings.change(session, ADMIN, {"books_layout": "{Title}"})
    job = bulk.start(session, ADMIN, title="everything")

    started = time.monotonic()
    steps = 0
    while not bulk.plan_step(session, job, batch=5000):
        steps += 1
    built = time.monotonic() - started

    # None of these folders is on disk, so every row is a warning (it cannot be moved): the paging is what is measured.
    assert job.state == "ready" and (job.seen, job.to_move, job.warned) == (total, 0, total)
    count = session.scalar(select(func.count()).select_from(BulkRow).where(BulkRow.job_id == job.id))
    assert count == total
    for after in (0, total // 2, total - 100):
        began = time.monotonic()
        page = bulk.rows_page(session, job.id, status="warning", after=after)
        assert len(page) == bulk.PAGE_SIZE and time.monotonic() - began < 0.5
    began = time.monotonic()
    assert bulk.groups(session, job.id) == [] and time.monotonic() - began < 0.5
    assert built < 240
