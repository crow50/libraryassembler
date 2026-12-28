"""Layout, sidecars and journal-first placement (#146, spec 4.9).

The ticket's tests: an upload ends up in the layout with its sidecars and a copy on the media page, every move has a
journal entry, and each recovery case has a test. Files are real, in a temporary folder; the "crash" is a ``SystemExit``
raised after the intent is committed and before (or after) the file is touched.
"""
from __future__ import annotations

import errno
import io
import os
import zipfile
from pathlib import Path

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import identify, organize, recovery, review, service
from libraryassembler.ingestion.models import Item
from libraryassembler.library import files as library_files
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Part
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Activity, JournalEntry, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, JournalMethod, Through
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

from test_identification import epub, mp3, named

SAM = Acting(Actor.member(1, "Sam"), Role.MEMBER, Through.WEB, 1)
ADMIN = Acting(Actor.member(99, "Setup"), Role.ADMIN, Through.WEB, 99)
KINGS = "The Way of Kings"
SANDERSON = "Brandon Sanderson"


@pytest.fixture
def library(make_ready_app, tmp_path):
    app = make_ready_app("placement")
    (tmp_path / "books").mkdir()
    (tmp_path / "audio").mkdir()
    session = get_session_factory(app)()
    with app.app_context():
        settings.change(session, ADMIN, {"books_root": str(tmp_path / "books"),
                                         "audiobooks_root": str(tmp_path / "audio")})
        session.commit()
    yield app, session, tmp_path
    session.rollback()
    session.close()


def arrive(session, kind, files, *, place=True):
    """Upload, identify and (by default) organize, as the page does."""
    arrival = service.receive_upload(session, SAM, kind, named(files))
    identify.identify_arrival(session, SAM, arrival)
    if place:
        organize.organize_arrival(session, SAM, arrival, sleep=lambda seconds: None)
    return arrival


def tree(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*")
                  if path.is_file() and ".libraryassembler" not in path.parts)


def one_book(session, tmp, **extra):
    arrival = arrive(session, "book", {"kings.epub": epub(KINGS, (SANDERSON,), **extra)})
    return arrival, arrival.items[0]


# --- an upload ends up in the layout ---------------------------------------------------------------------------------


def test_an_epub_is_placed_in_author_and_title_with_its_file_name_and_sidecars_and_a_copy_is_made(library):
    app, session, tmp = library
    data = epub(KINGS, (SANDERSON,), isbn="9780765326355", extra=(
        '<dc:publisher>Tor</dc:publisher><dc:date>2010-08-31</dc:date>'
        '<meta name="calibre:series" content="The Stormlight Archive"/>'
        '<meta name="calibre:series_index" content="1"/>'))

    arrival = arrive(session, "book", {"kings.epub": data})

    item = arrival.items[0]
    folder = tmp / "books" / SANDERSON / KINGS
    assert tree(tmp / "books") == [f"{SANDERSON}/{KINGS}/{KINGS} - {SANDERSON}.epub",
                                   f"{SANDERSON}/{KINGS}/metadata.opf"]
    assert (folder / f"{KINGS} - {SANDERSON}.epub").read_bytes() == data
    assert not (Path(arrival.origin) / "kings.epub").exists()  # an upload moves
    assert (item.state, item.reason_code) == ("organized", None)
    copy = session.get(Copy, item.copy_id)
    assert (copy.format, copy.state, copy.source) == ("epub", "organized", "upload")
    assert copy.folder == f"{SANDERSON}/{KINGS}"
    assert (copy.edition_identifier, copy.publisher, copy.year) == ("9780765326355", "Tor", 2010)
    [part] = copy.parts
    assert (part.position, part.path, part.size) == (1, f"{KINGS} - {SANDERSON}.epub", len(data))
    assert item.media.copies == [copy]
    opf = (folder / "metadata.opf").read_text(encoding="utf-8")
    assert "<dc:title>The Way of Kings</dc:title>" in opf and ">Brandon Sanderson</dc:creator>" in opf
    assert 'name="calibre:series" content="The Stormlight Archive"' in opf and 'content="1"' in opf
    assert 'opf:scheme="ISBN">9780765326355<' in opf


def test_an_audiobook_keeps_its_part_names_and_order_and_carries_its_cover_along(library):
    app, session, tmp = library
    parts = {f"Dune/Part {n}.mp3": mp3(tmp, TALB="Dune", TIT2=f"Ch {n}", TPE1="Frank Herbert", TPE2="Scott Brick")
             for n in (1, 2, 10)}
    parts["Dune/cover.jpg"] = b"\xff\xd8 a cover"
    parts["Dune/notes.txt"] = b"notes"

    arrival = arrive(session, "audiobook", parts)

    assert tree(tmp / "audio") == ["Frank Herbert/Dune/Part 1.mp3", "Frank Herbert/Dune/Part 10.mp3",
                                   "Frank Herbert/Dune/Part 2.mp3", "Frank Herbert/Dune/cover.jpg",
                                   "Frank Herbert/Dune/metadata.opf", "Frank Herbert/Dune/notes.txt"]
    copy = session.get(Copy, arrival.items[0].copy_id)
    assert [(part.position, part.path) for part in copy.parts] == [
        (1, "Part 1.mp3"), (2, "Part 2.mp3"), (3, "Part 10.mp3")]  # in natural order, not stored order
    assert (copy.format, copy.narrator) == ("mp3", "Scott Brick")
    opf = (tmp / "audio" / "Frank Herbert" / "Dune" / "metadata.opf").read_text(encoding="utf-8")
    assert ">Scott Brick</dc:creator>" in opf and "nrt" in opf


def test_an_epubs_own_cover_is_written_as_cover_jpg(library):
    app, session, tmp = library
    book = io.BytesIO()
    with zipfile.ZipFile(book, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>""")
        archive.writestr("OEBPS/content.opf", """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
<dc:title>Covered</dc:title><dc:creator opf:role="aut">Some One</dc:creator>
<meta name="cover" content="cov"/></metadata>
<manifest><item id="cov" href="images/cover.jpeg" media-type="image/jpeg"/></manifest></package>""")
        archive.writestr("OEBPS/images/cover.jpeg", b"\xff\xd8 the cover")

    arrive(session, "book", {"covered.epub": book.getvalue()})

    assert (tmp / "books" / "Some One" / "Covered" / "cover.jpg").read_bytes() == b"\xff\xd8 the cover"


def test_a_media_with_no_authors_goes_under_unknown_author_and_an_existing_folder_is_reused_whatever_its_case(library):
    app, session, tmp = library
    (tmp / "books" / "brandon sanderson").mkdir()
    media_service.create_media(session, SAM, kind="book", title="Mystery", identifier_pairs=[("isbn", "9780441013593")])
    arrive(session, "book", {"m.epub": epub("Mystery", (), isbn="9780441013593")})
    arrive(session, "book", {"k.epub": epub(KINGS, (SANDERSON,))})

    folders = sorted(path.name for path in (tmp / "books").iterdir() if not path.name.startswith("."))
    assert folders == ["Unknown Author", "brandon sanderson"]
    assert (tmp / "books" / "brandon sanderson" / KINGS).is_dir()  # not a second "Brandon Sanderson"


def test_the_template_is_the_households_and_tokens_fill_in(library):
    app, session, tmp = library
    settings.change(session, ADMIN, {"books_layout": "{Author}/{Series}/{SeriesPosition} - {Title}"})

    arrive(session, "book", {"k.epub": epub(KINGS, (SANDERSON,), extra=(
        '<meta name="calibre:series" content="Stormlight"/><meta name="calibre:series_index" content="1"/>'))})

    assert (tmp / "books" / SANDERSON / "Stormlight" / f"01 - {KINGS}").is_dir()


# --- every move is journaled -----------------------------------------------------------------------------------------


def test_every_move_has_a_journal_entry_written_before_it_and_marked_done_and_History_says_where_it_went(library):
    app, session, tmp = library
    arrival, item = one_book(session, tmp)

    entries = session.scalars(select(JournalEntry)).all()
    [entry] = entries
    assert (entry.state, entry.method) == ("done", JournalMethod.RENAME.value)
    assert entry.source_path == str(Path(arrival.origin) / "kings.epub")
    assert entry.destination_path == str(tmp / "books" / SANDERSON / KINGS / f"{KINGS} - {SANDERSON}.epub")
    assert (entry.expected_size, entry.content_hash) == (item.files[0].size, item.files[0].content_hash)
    assert entry.activity.kind == ActivityKind.MOVE.value and entry.activity.outcome == "succeeded"
    kinds = [line.kind for line in history.copy_history(session, item.copy_id).items]
    assert kinds.count(ActivityKind.MOVE.value) == 1 and kinds.count(ActivityKind.ITEM_TRANSITION.value) == 2


# --- a second copy, and a name that cannot be made free --------------------------------------------------------------


def test_a_second_copy_of_a_media_is_a_sibling_folder_told_apart_and_a_third_that_cannot_be_is_review_not_overwritten(
        library):
    app, session, tmp = library
    _, first = one_book(session, tmp, isbn="9780765326355")
    second_data = epub(KINGS, (SANDERSON,), isbn="9780765326355", extra="<dc:description>another file</dc:description>")
    third_data = epub(KINGS, (SANDERSON,), isbn="9780765326355", extra="<dc:description>a third file</dc:description>")

    # Nobody asked for these, and the library holds the book: each waits in review (replace, keep both or leave out)
    # and "keep both" files it as a second copy (#264).
    second = arrive(session, "book", {"two.epub": second_data}).items[0]
    assert (second.state, second.reason_code) == ("in_review", "review_held_media")
    second = review.pick(session, SAM, second.id, first.media_id)
    third = arrive(session, "book", {"three.epub": third_data}).items[0]
    third = review.pick(session, SAM, third.id, first.media_id)

    assert sorted(path.name for path in (tmp / "books" / SANDERSON).iterdir()) == [KINGS, f"{KINGS} (epub)"]
    assert second.media_id == first.media_id and second.copy_id != first.copy_id
    assert (third.state, third.reason_code) == ("in_review", "review_name_collision")
    assert "Nothing was overwritten" in service.reason_sentence(third)
    assert (Path(third.arrival.origin) / "three.epub").read_bytes() == third_data  # left where it arrived
    assert (tmp / "books" / SANDERSON / f"{KINGS} (epub)" / f"{KINGS} - {SANDERSON}.epub").read_bytes() == second_data


def test_a_second_copy_in_another_format_is_told_apart_by_format(library):
    app, session, tmp = library
    media_service.create_media(session, SAM, kind="book", title="Dune", authors="Frank Herbert",
                               identifier_pairs=[("isbn", "9780441013593")])
    arrive(session, "book", {"d.epub": epub("Dune", ("Frank Herbert",), isbn="9780441013593")})
    pdf_arrival = service.receive_upload(session, SAM, "book", named({"d.pdf": b"%PDF fake"}))
    item = pdf_arrival.items[0]
    item.media_id, item.state = session.scalar(select(Copy.media_id)), "identified"  # a person identified it
    item.evidence = {}

    organize.organize_item(session, SAM, item)

    assert item.state == "organized"
    assert sorted(path.name for path in (tmp / "books" / "Frank Herbert").iterdir()) == ["Dune", "Dune (pdf)"]


# --- placement by source ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("setting, source_stays, same_inode", [
    ("default", False, False), ("move", False, False), ("hardlink", True, True), ("copy", True, False)])
def test_placement_follows_the_household_setting_for_uploads(library, setting, source_stays, same_inode):
    app, session, tmp = library
    settings.change(session, ADMIN, {"placement_upload": setting})

    arrival, item = one_book(session, tmp)

    source = Path(arrival.origin) / "kings.epub"
    destination = tmp / "books" / SANDERSON / KINGS / f"{KINGS} - {SANDERSON}.epub"
    assert source.exists() is source_stays and destination.exists()
    if source_stays:
        assert (os.stat(source).st_ino == os.stat(destination).st_ino) is same_inode
        assert source.read_bytes() == destination.read_bytes()
    [entry] = session.scalars(select(JournalEntry)).all()
    assert entry.method == {"default": "rename", "move": "rename", "hardlink": "hardlink", "copy": "copy"}[setting]


def test_the_route_across_filesystems_is_a_verified_copy_and_only_a_move_removes_the_source():
    route = organize.route

    assert route("default", True) == (JournalMethod.RENAME, False)
    assert route("default", False) == (JournalMethod.COPY, True)
    assert route("hardlink", True) == (JournalMethod.HARDLINK, False)
    assert route("hardlink", False) == (JournalMethod.COPY, False)
    assert route("copy", True) == (JournalMethod.COPY, False)


def make_move(tmp_path, data=b"book bytes"):
    from libraryassembler.ingestion.models import ItemFile

    source, destination = tmp_path / "in" / "a.epub", tmp_path / "out" / "a.epub"
    source.parent.mkdir(), destination.parent.mkdir()
    source.write_bytes(data)
    import hashlib

    file = ItemFile(position=1, role="part", path="a.epub", size=len(data),
                    content_hash=hashlib.sha256(data).hexdigest())
    return organize.Move(file, source, destination, "a.epub"), (len(data), file.content_hash)


def test_a_verified_copy_renames_into_place_and_removes_the_source_only_when_asked(tmp_path):
    move, expected = make_move(tmp_path)
    temp = move.destination.parent / ".a.epub.tmp"

    organize.perform(move, JournalMethod.COPY, True, temp, expected)

    assert move.destination.read_bytes() == b"book bytes" and not move.source.exists() and not temp.exists()


def test_a_copy_that_does_not_match_is_refused_removes_its_temporary_file_and_keeps_the_source(tmp_path):
    move, (size, digest) = make_move(tmp_path)
    temp = move.destination.parent / ".a.epub.tmp"

    with pytest.raises(organize.Failure) as raised:
        organize.perform(move, JournalMethod.COPY, True, temp, (size, "0" * 64))

    assert raised.value.code == "ingest_unreadable_or_corrupt" and "did not match" in raised.value.details["error"]
    assert move.source.exists() and not move.destination.exists() and not temp.exists()


def test_nothing_is_overwritten_a_taken_destination_is_an_error_and_both_files_are_untouched(tmp_path):
    move, expected = make_move(tmp_path)
    move.destination.write_bytes(b"somebody else's file")

    for method in JournalMethod:
        with pytest.raises(FileExistsError):
            organize.perform(move, method, True, move.destination.parent / ".t", expected)

    assert move.destination.read_bytes() == b"somebody else's file" and move.source.read_bytes() == b"book bytes"


# --- failures: transient is retried, permanent fails at once ---------------------------------------------------------


def identified(session, tmp):
    arrival = arrive(session, "book", {"kings.epub": epub(KINGS, (SANDERSON,))}, place=False)
    return arrival, arrival.items[0]


def flaky(monkeypatch, failures):
    real, calls = organize.perform, []

    def perform(*args, **kwargs):
        calls.append(1)
        if failures and len(calls) <= len(failures):
            raise failures[len(calls) - 1]
        return real(*args, **kwargs)

    monkeypatch.setattr(organize, "perform", perform)
    return calls


def test_a_busy_disk_is_tried_again_after_a_wait_and_then_succeeds(library, monkeypatch):
    app, session, tmp = library
    arrival, item = identified(session, tmp)
    calls = flaky(monkeypatch, [OSError(errno.EBUSY, "busy"), OSError(errno.EAGAIN, "again")])
    waited = []

    organize.organize_item(session, SAM, item, sleep=waited.append)

    assert item.state == "organized" and len(calls) == 3 and waited == [1.0, 5.0]


def test_a_share_that_stays_offline_fails_the_item_after_three_attempts_with_the_reason(library, monkeypatch):
    app, session, tmp = library
    arrival, item = identified(session, tmp)
    flaky(monkeypatch, [OSError(errno.EIO, "I/O error")] * 5)

    organize.organize_item(session, SAM, item, sleep=lambda seconds: None)

    assert (item.state, item.reason_code) == ("failed", "ingest_retries_used_up")
    assert item.reason_details["attempts"] == 3 and "I/O error" in item.reason_details["error"]
    assert (Path(arrival.origin) / "kings.epub").exists()  # nothing moved
    [entry] = session.scalars(select(JournalEntry)).all()
    assert entry.state == "failed" and entry.activity.reason_code == "ingest_retries_used_up"
    assert session.get(Copy, item.copy_id).state == "failed"


@pytest.mark.parametrize("error", [OSError(errno.EACCES, "Permission denied"), OSError(errno.ENOSPC, "No space left"),
                                   OSError(errno.ENAMETOOLONG, "File name too long")])
def test_a_permanent_error_fails_at_once_without_retrying(library, monkeypatch, error):
    app, session, tmp = library
    arrival, item = identified(session, tmp)
    calls = flaky(monkeypatch, [error] * 5)

    organize.organize_item(session, SAM, item, sleep=lambda seconds: pytest.fail("waited for a permanent error"))

    assert (item.state, item.reason_code) == ("failed", "ingest_destination_unworkable") and len(calls) == 1
    assert error.strerror in service.reason_sentence(item)


def test_a_missing_source_is_unreadable_not_a_crash(library):
    app, session, tmp = library
    arrival, item = identified(session, tmp)
    (Path(arrival.origin) / "kings.epub").unlink()

    organize.organize_item(session, SAM, item)

    assert (item.state, item.reason_code) == ("failed", "ingest_unreadable_or_corrupt")


def test_a_kind_whose_root_has_gone_fails_the_item_with_a_reason(library):
    app, session, tmp = library
    arrival, item = identified(session, tmp)
    from libraryassembler.library import roots

    original = roots.root_for
    roots.root_for = lambda session, kind: None
    try:
        organize.organize_item(session, SAM, item)
    finally:
        roots.root_for = original

    assert (item.state, item.reason_code) == ("failed", "ingest_destination_unworkable")


def test_a_failed_item_that_is_tried_again_carries_on_with_the_files_already_in_place(library, monkeypatch):
    app, session, tmp = library
    arrival = arrive(session, "audiobook", {f"Dune/{n}.mp3": mp3(tmp, TALB="Dune", TIT2=str(n), TPE1="Frank Herbert")
                                            for n in (1, 2)}, place=False)
    item = arrival.items[0]
    real, count = organize.perform, []

    def perform(*args, **kwargs):
        count.append(1)
        if len(count) == 2:
            raise OSError(errno.EACCES, "Permission denied")
        return real(*args, **kwargs)

    monkeypatch.setattr(organize, "perform", perform)
    organize.organize_item(session, SAM, item)
    assert item.state == "failed" and (tmp / "audio" / "Frank Herbert" / "Dune" / "1.mp3").exists()
    assert not (tmp / "audio" / "Frank Herbert" / "Dune" / "2.mp3").exists()

    monkeypatch.setattr(organize, "perform", real)
    item.state = "identified"
    organize.organize_item(session, SAM, item)

    assert item.state == "organized" and session.scalar(select(func.count(Copy.id))) == 1  # the same copy, not a second
    assert [part.path for part in session.get(Copy, item.copy_id).parts] == ["1.mp3", "2.mp3"]
    assert tree(tmp / "audio").count("Frank Herbert/Dune/1.mp3") == 1


# --- recovery --------------------------------------------------------------------------------------------------------


class Crash(BaseException):
    """A power cut: not an error the code may catch."""


def crash_after(monkeypatch, make_scene):
    """Make the next placement stop dead after its intent is committed, leaving the disk as ``make_scene`` says."""
    def perform(move, method, remove_source, temp, expected):
        make_scene(move, temp)
        raise Crash

    monkeypatch.setattr(organize, "perform", perform)


def crashed_item(session, monkeypatch, tmp, scene, *, cross_filesystem=False):
    arrival, item = identified(session, tmp)
    if cross_filesystem:
        monkeypatch.setattr(organize, "route", lambda setting, same: (JournalMethod.COPY, True))
    crash_after(monkeypatch, scene)
    with pytest.raises(Crash):
        organize.organize_item(session, SAM, item)
    session.rollback()
    return arrival, session.get(Item, item.id)


def test_a_move_whose_file_was_placed_but_not_marked_done_is_marked_done_on_restart(library, monkeypatch):
    app, session, tmp = library

    def placed(move, temp):
        os.rename(move.source, move.destination)

    arrival, item = crashed_item(session, monkeypatch, tmp, placed)
    assert item.state == "organizing"

    outcomes = recovery.recover(session)

    assert [outcome.what for outcome in outcomes] == ["done"]
    [entry] = session.scalars(select(JournalEntry)).all()
    assert entry.state == "done" and entry.activity.outcome == "succeeded"
    assert (tmp / "books" / SANDERSON / KINGS / f"{KINGS} - {SANDERSON}.epub").exists()


def test_a_half_made_copy_is_discarded_and_the_item_tried_again_from_the_intact_source(library, monkeypatch):
    app, session, tmp = library

    def half_copied(move, temp):
        temp.write_bytes(b"half of the bo")

    arrival, item = crashed_item(session, monkeypatch, tmp, half_copied, cross_filesystem=True)
    temps = [path for path in (tmp / "books").rglob("*.part")]
    assert len(temps) == 1

    outcomes = recovery.recover(session)
    monkeypatch.undo()
    placed = recovery.organize_waiting(session, SAM)

    assert [outcome.what for outcome in outcomes] == ["retry"] and not list((tmp / "books").rglob("*.part"))
    assert [it.state for it in placed] == ["organized"]
    assert (tmp / "books" / SANDERSON / KINGS / f"{KINGS} - {SANDERSON}.epub").exists()
    assert not (Path(arrival.origin) / "kings.epub").exists()  # the retry (a copy move) removed it once verified


def test_an_intent_with_nothing_started_is_tried_again(library, monkeypatch):
    app, session, tmp = library
    arrival, item = crashed_item(session, monkeypatch, tmp, lambda move, temp: None)

    outcomes = recovery.recover(session)

    assert [outcome.what for outcome in outcomes] == ["retry"] and item.state == "identified"
    assert (Path(arrival.origin) / "kings.epub").exists()


def test_a_verified_copy_in_place_with_the_source_still_there_is_done_and_the_source_is_not_deleted(library,
                                                                                                    monkeypatch):
    app, session, tmp = library

    def copied(move, temp):
        move.destination.write_bytes(move.source.read_bytes())

    arrival, item = crashed_item(session, monkeypatch, tmp, copied, cross_filesystem=True)

    outcomes = recovery.recover(session)

    assert [outcome.what for outcome in outcomes] == ["done"]
    assert (Path(arrival.origin) / "kings.epub").exists()  # never deleted to settle a doubt


def test_both_ends_present_after_a_rename_is_ambiguous_nothing_is_deleted_and_the_item_fails_with_the_reason(
        library, monkeypatch):
    app, session, tmp = library

    def both(move, temp):
        move.destination.write_bytes(b"something else is here")

    arrival, item = crashed_item(session, monkeypatch, tmp, both)

    outcomes = recovery.recover(session)

    assert [outcome.what for outcome in outcomes] == ["ambiguous"]
    assert (item.state, item.reason_code) == ("failed", "attention_ambiguous_recovery")
    assert "kings.epub" in service.reason_sentence(item) or item.reason_details["source"].endswith("kings.epub")
    assert (Path(arrival.origin) / "kings.epub").exists() and any(
        path.read_bytes() == b"something else is here" for path in (tmp / "books").rglob("*.epub"))
    assert session.get(Copy, item.copy_id).state == "failed"


def test_nothing_anywhere_is_ambiguous_too(library, monkeypatch):
    app, session, tmp = library

    def vanished(move, temp):
        move.source.unlink()

    arrival, item = crashed_item(session, monkeypatch, tmp, vanished)

    assert [outcome.what for outcome in recovery.recover(session)] == ["ambiguous"]
    assert item.state == "failed"


def test_recovery_with_nothing_pending_does_nothing_and_a_finished_move_is_not_looked_at_again(library):
    app, session, tmp = library
    one_book(session, tmp)

    assert recovery.recover(session) == []


def test_a_server_that_starts_settles_cut_short_moves_and_places_what_was_waiting(library, monkeypatch):
    from libraryassembler import asgi

    app, session, tmp = library
    arrival, item = crashed_item(session, monkeypatch, tmp, lambda move, temp: None)
    session.commit()
    monkeypatch.undo()

    asgi._recover(app)

    session.expire_all()
    assert session.get(Item, item.id).state == "organized"
    assert (tmp / "books" / SANDERSON / KINGS / f"{KINGS} - {SANDERSON}.epub").exists()


# --- the pages -------------------------------------------------------------------------------------------------------


@pytest.fixture
def browser(library, add_member, sign_in):
    app, session, tmp = library
    add_member(app, "Sam", role="member")
    client = app.test_client()
    assert sign_in(client, "Sam").status_code == 303
    return app, client, tmp


def page(response) -> str:
    import html

    return html.unescape(response.get_data(as_text=True))


def test_an_uploaded_book_is_placed_shown_as_a_held_copy_and_can_be_downloaded(browser, csrf_token):
    app, client, tmp = browser
    data = epub(KINGS, (SANDERSON,))

    done = client.post("/upload", data={"csrf_token": csrf_token(client, "/upload"), "kind": "book",
                                        "files": [(io.BytesIO(data), "kings.epub")]},
                       content_type="multipart/form-data")

    assert "1 identified. 1 placed in the library." in page(client.get(done.headers["Location"]))
    media = page(client.get("/media/1"))
    assert "held" in media and f"{SANDERSON}/{KINGS}" in media and "from upload" in media
    assert f"{KINGS} - {SANDERSON}.epub" in media and "/copies/1/parts/1" in media
    download = client.get("/copies/1/parts/1")
    assert download.status_code == 200 and download.data == data
    disposition = download.headers["Content-Disposition"]
    assert "attachment" in disposition and f"{KINGS} - {SANDERSON}.epub" in disposition
    assert "held" in page(client.get("/"))


def test_a_part_that_is_not_there_or_escapes_the_root_is_never_served(browser, library, csrf_token):
    app, client, tmp = browser
    _, session, _ = library
    arrive(session, "book", {"kings.epub": epub(KINGS, (SANDERSON,))})
    session.commit()
    (tmp / "secret.txt").write_text("not a library file")

    assert client.get("/copies/1/parts/9").status_code == 404 and client.get("/copies/9/parts/1").status_code == 404
    copy = session.get(Copy, 1)
    session.get(Part, 1).path = "../../../secret.txt"
    session.commit()
    escaped = client.get("/copies/1/parts/1")
    assert escaped.status_code == 404 and b"not a library file" not in escaped.data
    with pytest.raises(Refusal):
        library_files.part_file(session, copy.id, 1)
    assert app.test_client().get("/copies/1/parts/1").status_code == 303  # not signed in


def test_the_summary_counts_what_was_placed_and_what_failed(library):
    app, session, tmp = library
    arrival = arrive(session, "book", {"a.epub": epub("One", ("A",)), "b.epub": b"junk"})

    assert identify.summary(2, arrival, []) == "Received 2 files as 2 items. 1 placed in the library. 1 needs a look."
    assert session.scalar(select(func.count(Activity.id)).where(Activity.kind == ActivityKind.MOVE.value)) == 1
