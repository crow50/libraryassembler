"""The drop folder and the background worker (#153, spec 4.8, ADR 0007).

The ticket's tests: a file dropped in the folder is organized after the settle time with its source removed, a growing
file is not touched, a failed copy leaves the source in place, and the worker can be ticked from a test. Time is passed
in, so nothing sleeps.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from libraryassembler import workers
from libraryassembler.database import get_session_factory, session_scope
from libraryassembler.ingestion import dropfolder, identify, service
from libraryassembler.ingestion.models import Arrival, ItemState
from libraryassembler.library.models import Copy
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

from test_identification import epub, mp3

ADMIN = Acting(Actor.member(99, "Setup"), Role.ADMIN, Through.WEB, 99)
BACKGROUND = identify.library_acting(Through.BACKGROUND)


@pytest.fixture
def house(make_ready_app, tmp_path):
    app = make_ready_app("drop")
    for name in ("books", "audio", "drop"):
        (tmp_path / name).mkdir()
    session = get_session_factory(app)()
    with app.app_context():
        settings.change(session, ADMIN, {"books_root": str(tmp_path / "books"),
                                         "audiobooks_root": str(tmp_path / "audio"),
                                         "drop_folder": str(tmp_path / "drop")})
        session.commit()
    yield app, session, tmp_path
    session.rollback()
    session.close()


def put(folder: Path, name: str, data: bytes, mtime: float | None = None) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


# --- noticing --------------------------------------------------------------------------------------------------------


def test_a_file_is_ready_only_after_its_size_and_time_have_held_still_for_the_settle_time(tmp_path):
    watcher = dropfolder.Watcher()
    put(tmp_path, "Dune.epub", b"one", mtime=1000)

    assert watcher.scan(tmp_path, 0) == []  # seen for the first time
    assert watcher.scan(tmp_path, 30) == []
    assert watcher.scan(tmp_path, 59.9) == []
    assert [entry.name for entry in watcher.scan(tmp_path, 60)] == ["Dune.epub"]


def test_a_file_that_is_still_growing_starts_the_wait_again(tmp_path):
    watcher = dropfolder.Watcher()
    path = put(tmp_path, "Dune.epub", b"one", mtime=1000)
    watcher.scan(tmp_path, 0)
    path.write_bytes(b"one two")  # grew
    assert watcher.scan(tmp_path, 40) == []

    assert watcher.scan(tmp_path, 99) == []  # 59 s since it changed
    assert [entry.name for entry in watcher.scan(tmp_path, 100)] == ["Dune.epub"]


def test_a_changed_modification_time_alone_counts_as_a_change(tmp_path):
    watcher = dropfolder.Watcher()
    path = put(tmp_path, "a.epub", b"same size", mtime=1000)
    watcher.scan(tmp_path, 0)
    os.utime(path, (2000, 2000))

    assert watcher.scan(tmp_path, 100) == []


def test_unfinished_downloads_and_hidden_files_are_never_ready(tmp_path):
    watcher = dropfolder.Watcher()
    for name in ("a.epub.part", "b.crdownload", "c.tmp", ".hidden.epub", "d.epub~", "e.!qB"):
        put(tmp_path, name, b"x")

    assert watcher.scan(tmp_path, 0) == [] and watcher.scan(tmp_path, 1000) == []


def test_a_folder_is_ready_when_everything_in_it_is_and_not_while_a_download_is_going_on_inside(tmp_path):
    watcher = dropfolder.Watcher()
    put(tmp_path, "Dune/1.mp3", b"1", mtime=1000)
    put(tmp_path, "Dune/2.mp3", b"2", mtime=1000)
    put(tmp_path, "Dune/3.mp3.part", b"3")
    watcher.scan(tmp_path, 0)
    assert watcher.scan(tmp_path, 100) == []  # an unfinished part is in there

    (tmp_path / "Dune" / "3.mp3.part").rename(tmp_path / "Dune" / "3.mp3")
    assert watcher.scan(tmp_path, 101) == []  # it has just changed shape
    [entry] = watcher.scan(tmp_path, 161)

    assert entry.name == "Dune" and entry.files == ("Dune/1.mp3", "Dune/2.mp3", "Dune/3.mp3")


def test_an_empty_folder_and_a_vanished_entry_are_nothing(tmp_path):
    watcher = dropfolder.Watcher()
    (tmp_path / "Empty").mkdir()
    gone = put(tmp_path, "gone.epub", b"x")
    watcher.scan(tmp_path, 0)
    gone.unlink()

    assert watcher.scan(tmp_path, 100) == [] and watcher.seen == {}
    assert dropfolder.Watcher().scan(tmp_path / "missing", 0) == []


# --- the kind --------------------------------------------------------------------------------------------------------


def test_the_kind_comes_from_the_formats_and_a_mixed_or_unknown_entry_is_left_for_a_person(house):
    app, session, tmp = house
    entry = lambda *files: dropfolder.Entry("x", files)  # noqa: E731

    assert dropfolder.kind_of(session, entry("a.epub")).value == "book"
    assert dropfolder.kind_of(session, entry("a/1.mp3", "a/cover.jpg")).value == "audiobook"
    assert dropfolder.kind_of(session, entry("a/1.mp3", "a/b.pdf")) is None
    assert dropfolder.kind_of(session, entry("notes.txt")) is None
    assert dropfolder.kind_of(session, entry("movie.mkv")) is None


# --- taking in -------------------------------------------------------------------------------------------------------


def test_a_book_is_copied_into_staging_hashed_and_only_then_removed_from_the_drop_folder(house):
    app, session, tmp = house
    data = epub("Dune", ("Frank Herbert",))
    source = put(tmp / "drop", "Dune.epub", data)

    arrival = dropfolder.take_in(session, BACKGROUND, tmp / "drop", dropfolder.Entry("Dune.epub", ("Dune.epub",)))

    assert arrival.source == "drop_folder" and not source.exists()
    staged = tmp / "books" / ".libraryassembler" / "staging" / str(arrival.id) / "Dune.epub"
    assert staged.read_bytes() == data and arrival.origin == str(staged.parent)
    import hashlib

    assert arrival.items[0].files[0].content_hash == hashlib.sha256(data).hexdigest()


def test_a_folder_of_parts_is_taken_whole_with_its_folder_and_the_empty_folder_is_removed(house):
    app, session, tmp = house
    for n in (1, 2):
        put(tmp / "drop", f"Dune/{n}.mp3", mp3(tmp, TALB="Dune", TIT2=str(n), TPE1="Frank Herbert"))
    put(tmp / "drop", "Dune/cover.jpg", b"\xff\xd8")
    entry = dropfolder.Entry("Dune", ("Dune/1.mp3", "Dune/2.mp3", "Dune/cover.jpg"))

    arrival = dropfolder.take_in(session, BACKGROUND, tmp / "drop", entry)

    assert [(item.label, len(item.files)) for item in arrival.items] == [("Dune", 3)]
    assert list((tmp / "drop").iterdir()) == []


def test_files_of_a_format_nobody_takes_stay_in_the_drop_folder_and_so_does_their_folder(house):
    app, session, tmp = house
    put(tmp / "drop", "Dune/1.mp3", mp3(tmp, TALB="Dune", TPE1="Frank Herbert"))
    put(tmp / "drop", "Dune/readme.rtf", b"stays")

    dropfolder.take_in(session, BACKGROUND, tmp / "drop", dropfolder.Entry("Dune", ("Dune/1.mp3", "Dune/readme.rtf")))

    assert [str(path.relative_to(tmp / "drop")) for path in (tmp / "drop").rglob("*") if path.is_file()] == [
        "Dune/readme.rtf"]


def test_there_are_no_browser_limits_on_what_the_drop_folder_takes(house):
    app, session, tmp = house
    settings.change(session, ADMIN, {"upload_max_files": 1, "upload_max_file_gb": 0.1})
    names = ("a.epub", "b.epub", "c.epub")
    for name in names:
        put(tmp / "drop", name, epub(name[0], (name[0].upper(),)))

    arrival = dropfolder.take_in(session, BACKGROUND, tmp / "drop", dropfolder.Entry("x", names))

    assert len(arrival.items) == 3


def test_a_copy_that_fails_leaves_the_source_exactly_where_it_was(house, monkeypatch):
    app, session, tmp = house
    source = put(tmp / "drop", "Dune.epub", b"bytes")

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(service, "_write", broken)
    with pytest.raises(OSError):
        dropfolder.take_in(session, BACKGROUND, tmp / "drop", dropfolder.Entry("Dune.epub", ("Dune.epub",)))

    assert source.read_bytes() == b"bytes" and session.scalar(select(func.count(Arrival.id))) == 0
    assert list((tmp / "books" / ".libraryassembler" / "staging").iterdir()) == []


def test_a_source_that_cannot_be_removed_is_not_taken_in_again_until_it_changes(house, monkeypatch):
    app, session, tmp = house
    put(tmp / "drop", "Dune.epub", epub("Dune", ("Frank Herbert",)), mtime=1000)
    watcher = dropfolder.Watcher()
    watcher.scan(tmp / "drop", 0)
    [entry] = watcher.scan(tmp / "drop", 61)
    real = Path.unlink
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("no"))
                        if self.name == "Dune.epub" and "drop" in str(self) else real(self, *a, **k))

    dropfolder.take_in(session, BACKGROUND, tmp / "drop", entry, watcher)

    assert watcher.scan(tmp / "drop", 200) == []  # settled long ago, but it is stuck
    put(tmp / "drop", "Dune.epub", b"changed", mtime=5000)
    watcher.scan(tmp / "drop", 300)
    assert [e.name for e in watcher.scan(tmp / "drop", 361)] == ["Dune.epub"]


def test_an_entry_whose_kind_has_no_root_is_left_alone(house):
    app, session, tmp = house
    session.rollback()
    from libraryassembler.library import roots

    original = roots.root_for
    roots.root_for = lambda session, kind: None
    try:
        arrival = dropfolder.take_in(session, BACKGROUND, tmp / "drop", dropfolder.Entry("a.epub", ("a.epub",)))
    finally:
        roots.root_for = original

    assert arrival is None


# --- the worker ------------------------------------------------------------------------------------------------------


def test_a_tick_takes_in_what_has_settled_identifies_it_and_places_it_and_does_nothing_twice(house):
    app, session, tmp = house
    source = put(tmp / "drop", "Dune.epub", epub("Dune", ("Frank Herbert",)), mtime=1000)
    watcher = dropfolder.Watcher()

    first = workers.tick(app, watcher, 0)
    second = workers.tick(app, watcher, 61)
    third = workers.tick(app, watcher, 200)

    assert (first["taken_in"], first["placed"]) == (0, 0) and (second["taken_in"], second["placed"]) == (1, 1)
    assert (third["taken_in"], third["placed"]) == (0, 0) and not source.exists()
    assert (tmp / "books" / "Frank Herbert" / "Dune" / "Dune - Frank Herbert.epub").exists()
    with app.app_context(), session_scope(app) as check:
        assert check.scalar(select(func.count(Copy.id))) == 1
        assert check.scalar(select(Arrival.source)) == "drop_folder"


def test_a_file_that_is_still_growing_is_not_touched_by_a_tick(house):
    app, session, tmp = house
    path = put(tmp / "drop", "Dune.epub", epub("Dune", ("Frank Herbert",)), mtime=1000)
    watcher = dropfolder.Watcher()
    workers.tick(app, watcher, 0)
    path.write_bytes(path.read_bytes() + b"more")

    assert workers.tick(app, watcher, 61)["taken_in"] == 0 and path.exists()
    assert workers.tick(app, watcher, 122)["taken_in"] == 1 and not path.exists()


def test_a_tick_also_places_what_was_identified_and_waiting(house):
    app, session, tmp = house
    arrival = service.receive_upload(session, BACKGROUND, "book", [("a.epub", __import__("io").BytesIO(epub()))])
    identify.identify_arrival(session, BACKGROUND, arrival)
    session.commit()
    assert arrival.items[0].state == ItemState.IDENTIFIED.value

    assert workers.tick(app, dropfolder.Watcher(), 0)["placed"] == 1


def test_one_bad_entry_does_not_stop_the_tick_or_the_worker(house, monkeypatch, caplog):
    app, session, tmp = house
    put(tmp / "drop", "a.epub", epub("A", ("A",)), mtime=1000)
    put(tmp / "drop", "b.epub", epub("B", ("B",)), mtime=1000)
    real = dropfolder.take_in

    def flaky(session, acting, folder, entry, watcher=None):
        if entry.name == "a.epub":
            raise RuntimeError("boom")
        return real(session, acting, folder, entry, watcher)

    monkeypatch.setattr(dropfolder, "take_in", flaky)
    watcher = dropfolder.Watcher()
    workers.tick(app, watcher, 0)

    done = workers.tick(app, watcher, 61)

    assert done["taken_in"] == 1 and (tmp / "drop" / "a.epub").exists() and not (tmp / "drop" / "b.epub").exists()
    assert "could not be taken in" in caplog.text


def test_the_worker_ticks_until_it_is_stopped_and_survives_a_failing_tick(house, monkeypatch):
    app, session, tmp = house
    ticks, waits = [], []
    monkeypatch.setattr(workers, "tick", lambda app, watcher, now=None: ticks.append(1) or (_ for _ in ()).throw(
        RuntimeError("tick failed")) if len(ticks) == 0 else ticks.append(1))
    worker = workers.Worker(app, 0.01, sleep=lambda seconds: waits.append(seconds) or len(waits) >= 3)

    worker.run()

    assert len(ticks) == 3 and waits == [0.01, 0.01, 0.01]


def test_a_started_worker_is_a_daemon_that_stops_when_asked(house):
    app, session, tmp = house

    worker = workers.start(app, interval=0.01)
    try:
        assert worker.daemon and worker.is_alive() and app.extensions["worker"] is worker
    finally:
        worker.stop()
        worker.join(timeout=5)

    assert not worker.is_alive()


def test_a_starting_server_starts_the_worker_but_a_test_app_does_not(house, monkeypatch):
    from libraryassembler import asgi

    app, session, tmp = house
    started = []
    monkeypatch.setattr(workers, "start", lambda flask_app, *args, **kwargs: started.append(flask_app))
    monkeypatch.setattr(asgi, "_recover", lambda flask_app: None)
    monkeypatch.setattr("libraryassembler.members.setup.announce", lambda *args, **kwargs: None)
    config = app.config["APP_CONFIG"]

    asgi.create_asgi_app(config, announce_setup=True)  # a test app: TESTING is on
    assert started == []
    config.testing = False
    asgi.create_asgi_app(config, announce_setup=True)
    asgi.create_asgi_app(config)  # building an app for any other purpose starts nothing

    assert len(started) == 1


def test_the_worker_is_stopped_and_waited_for_at_exit(house, monkeypatch):
    app, session, tmp = house
    registered = []
    monkeypatch.setattr("atexit.register", lambda function, *args: registered.append((function, args)))

    worker = workers.start(app, interval=0.01)
    function, args = registered[0]
    function(*args)

    assert not worker.is_alive()
