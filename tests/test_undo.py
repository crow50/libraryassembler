"""Undo at three levels (#147, spec 4.3): one move, a copy's organization, a whole arrival.

The ticket's tests: undo restores the staging state, History shows the undo, and the refusals have tests (a file that
changed, a place that is taken, a member undoing what somebody else brought). It never guesses and a refusal changes
nothing.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import organize, recovery, service, undo
from libraryassembler.library.models import Copy, Part
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Entity, JournalEntry, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, EntityKind, JournalMethod, Through
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

from test_identification import epub, mp3
from test_placement import ADMIN, KINGS, SAM, SANDERSON, arrive, tree

OTHER = Acting(Actor.member(5, "Other"), Role.MEMBER, Through.WEB, 5)
KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


class _Refused:
    def __init__(self, code):
        self.code = code
        self.refusal = None

    def __enter__(self):
        return self

    def __exit__(self, kind, error, tb):
        assert isinstance(error, Refusal) and error.code == self.code, repr(error)
        self.refusal = error
        return True


def refused(code):
    return _Refused(code)


@pytest.fixture
def library(make_ready_app, tmp_path):
    """The same two roots as the placement tests: a books root and an audiobooks root, and a session."""
    app = make_ready_app("undo")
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


def placed_book(session, tmp, **extra):
    arrival = arrive(session, "book", {"kings.epub": epub(KINGS, (SANDERSON,), **extra)})
    return arrival, arrival.items[0]


def library_file(tmp):
    return tmp / "books" / SANDERSON / KINGS / f"{KINGS} - {SANDERSON}.epub"


# --- undoing a copy --------------------------------------------------------------------------------------------------


def test_undoing_a_copy_puts_the_file_back_where_it_arrived_and_removes_what_the_library_added(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    data = library_file(tmp).read_bytes()
    copy_id, media_id = item.copy_id, item.media_id
    assert tree(tmp / "books") != []

    done = undo.undo_copy(session, SAM, copy_id)

    assert done is item and (item.state, item.reason_code) == ("in_review", "review_undone")
    assert "taken back out of the library" in service.reason_sentence(item)
    assert (Path(arrival.origin) / "kings.epub").read_bytes() == data
    assert list((tmp / "books").glob("*")) == [tmp / "books" / ".libraryassembler"]  # the folders it made are gone
    assert session.get(Copy, copy_id) is None and session.scalar(select(func.count(Part.id))) == 0
    assert item.copy_id is None and item.media_id == media_id
    assert session.get(type(item.media), media_id).copies == []  # the media stays; it is no longer held


def test_the_undo_is_a_journaled_activity_that_invalidates_the_move_and_History_shows_it(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy_id = item.copy_id
    [move] = session.scalars(select(JournalEntry)).all()
    original_move = move.activity

    undo.undo_copy(session, SAM, copy_id)

    entries = session.scalars(select(JournalEntry).order_by(JournalEntry.activity_id)).all()
    assert [entry.activity.kind for entry in entries] == ["move", "undo"] and all(e.state == "done" for e in entries)
    back = entries[1]
    assert (back.source_path, back.destination_path) == (move.destination_path, move.source_path)
    assert original_move.invalidated_by_id == back.activity_id
    kinds = [line.kind for line in history.copy_history(session, copy_id).items]
    assert ActivityKind.UNDO.value in kinds and ActivityKind.MOVE.value in kinds
    entity = session.scalar(select(Entity).where(Entity.kind == EntityKind.COPY.value,
                                                 Entity.subject_id == str(copy_id)))
    assert entity.invalidated_by_id == back.activity_id


def test_an_undone_item_is_not_placed_again_by_the_next_start(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    undo.undo_copy(session, SAM, item.copy_id)

    assert recovery.organize_waiting(session, SAM) == [] and item.state == "in_review"
    assert not library_file(tmp).exists()


def test_every_part_of_an_audiobook_goes_back_in_order_with_its_extras(library):
    app, session, tmp = library
    parts = {f"Dune/Part {n}.mp3": mp3(tmp, TALB="Dune", TIT2=str(n), TPE1="Frank Herbert") for n in (1, 2, 3)}
    parts["Dune/cover.jpg"] = b"\xff\xd8 cover"
    arrival = arrive(session, "audiobook", parts)
    before = {path: (Path(arrival.origin) / path) for path in parts}

    undo.undo_arrival(session, SAM, arrival.id)

    assert all(path.exists() for path in before.values()) and tree(tmp / "audio") == []
    assert [path.read_bytes() for path in before.values()] == list(parts.values())


def test_a_folder_that_still_holds_somebody_elses_file_is_kept_and_only_ours_go(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    (tmp / "books" / SANDERSON / KINGS / "my notes.txt").write_text("mine")

    undo.undo_copy(session, SAM, item.copy_id)

    assert tree(tmp / "books") == [f"{SANDERSON}/{KINGS}/my notes.txt"]
    assert (Path(arrival.origin) / "kings.epub").exists()


def test_a_cover_the_library_took_from_the_epub_goes_with_the_sidecars(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    (tmp / "books" / SANDERSON / KINGS / "cover.jpg").write_bytes(b"made by the library")

    undo.undo_copy(session, SAM, item.copy_id)

    assert tree(tmp / "books") == []


# --- it never guesses: a refusal changes nothing ---------------------------------------------------------------------


def snapshot(tmp):
    return {path: path.read_bytes() for path in tmp.rglob("*") if path.is_file()}


def test_a_file_that_changed_since_it_was_placed_is_refused_and_nothing_is_moved(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    library_file(tmp).write_bytes(b"edited by another program")
    before = snapshot(tmp)

    with refused("undo_file_changed") as why:
        undo.undo_copy(session, SAM, item.copy_id)

    assert why.refusal.status == 409 and "has changed" in why.refusal.detail
    assert snapshot(tmp) == before and item.state == "organized" and item.copy_id is not None


def test_a_file_that_is_gone_is_refused_the_same_way(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    library_file(tmp).unlink()

    with refused("undo_file_changed"):
        undo.undo_copy(session, SAM, item.copy_id)

    assert item.state == "organized"


def test_an_original_place_that_is_taken_is_refused_and_nothing_is_moved(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    (Path(arrival.origin) / "kings.epub").write_bytes(b"somebody put another file here")
    before = snapshot(tmp)

    with refused("undo_place_taken") as why:
        undo.undo_copy(session, SAM, item.copy_id)

    assert "kings.epub" in why.refusal.detail and snapshot(tmp) == before and item.state == "organized"


def test_when_the_second_file_cannot_be_put_back_the_first_is_not_moved_either(library):
    app, session, tmp = library
    parts = {f"Dune/{n}.mp3": mp3(tmp, TALB="Dune", TIT2=str(n), TPE1="Frank Herbert") for n in (1, 2)}
    arrival = arrive(session, "audiobook", parts)
    (tmp / "audio" / "Frank Herbert" / "Dune" / "2.mp3").write_bytes(b"changed")
    before = snapshot(tmp)

    with refused("undo_file_changed"):
        undo.undo_copy(session, SAM, arrival.items[0].copy_id)

    assert snapshot(tmp) == before and arrival.items[0].state == "organized"


def test_nothing_that_is_not_placed_can_be_undone_and_a_missing_copy_is_a_404(library):
    app, session, tmp = library
    arrival = arrive(session, "book", {"j.epub": b"junk"})

    with refused("copy_not_found") as missing:
        undo.undo_copy(session, SAM, 999)
    assert missing.refusal.status == 404
    with refused("undo_not_placed") as nothing:
        undo.undo_arrival(session, SAM, arrival.id)
    assert nothing.refusal.status == 409 and "Arrival" in nothing.refusal.detail
    with refused("arrival_not_found"):
        undo.undo_arrival(session, SAM, 999)


def test_a_copy_cannot_be_undone_twice(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy_id = item.copy_id
    undo.undo_copy(session, SAM, copy_id)

    with refused("copy_not_found"):
        undo.undo_copy(session, SAM, copy_id)


# --- placements that kept their source -------------------------------------------------------------------------------


@pytest.mark.parametrize("setting", ["hardlink", "copy"])
def test_undoing_a_placement_that_kept_its_source_removes_the_redundant_file_and_keeps_the_source(library, setting):
    app, session, tmp = library
    settings.change(session, ADMIN, {"placement_upload": setting})
    arrival, item = placed_book(session, tmp)
    source = Path(arrival.origin) / "kings.epub"
    data = source.read_bytes()

    undo.undo_copy(session, SAM, item.copy_id)

    assert source.read_bytes() == data and tree(tmp / "books") == [] and item.state == "in_review"


def test_a_source_that_no_longer_matches_makes_the_place_taken_even_for_a_copy(library):
    app, session, tmp = library
    settings.change(session, ADMIN, {"placement_upload": "copy"})
    arrival, item = placed_book(session, tmp)
    (Path(arrival.origin) / "kings.epub").write_bytes(b"changed since")

    with refused("undo_place_taken"):
        undo.undo_copy(session, SAM, item.copy_id)

    assert library_file(tmp).exists()


def test_across_filesystems_the_file_goes_back_by_a_verified_copy(library, monkeypatch):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    data = library_file(tmp).read_bytes()
    monkeypatch.setattr(organize, "_same_filesystem", lambda source, folder: False)

    undo.undo_copy(session, SAM, item.copy_id)

    assert (Path(arrival.origin) / "kings.epub").read_bytes() == data and not library_file(tmp).exists()
    methods = [entry.method for entry in session.scalars(select(JournalEntry).order_by(JournalEntry.activity_id))]
    assert methods == [JournalMethod.RENAME.value, JournalMethod.COPY.value]
    assert not list(Path(arrival.origin).glob("*.part"))


# --- an arrival ------------------------------------------------------------------------------------------------------


def test_undoing_an_arrival_takes_back_what_it_placed_and_leaves_what_waited(library):
    app, session, tmp = library
    arrival = arrive(session, "book", {"a.epub": epub("One", ("A",)), "b.epub": epub("Two", ("B",)),
                                       "junk.epub": b"junk"})

    items = undo.undo_arrival(session, SAM, arrival.id)

    assert sorted(item.label for item in items) == ["a", "b"]
    assert [item.state for item in arrival.items] == ["in_review", "in_review", "in_review"]
    assert tree(tmp / "books") == [] and sorted(p.name for p in Path(arrival.origin).iterdir()) == [
        "a.epub", "b.epub", "junk.epub"]
    assert session.scalar(select(func.count(Copy.id))) == 0


def test_an_arrival_is_taken_back_whole_or_not_at_all(library):
    app, session, tmp = library
    arrival = arrive(session, "book", {"a.epub": epub("One", ("A",)), "b.epub": epub("Two", ("B",))})
    (tmp / "books" / "B" / "Two" / "Two - B.epub").write_bytes(b"changed")
    before = snapshot(tmp)

    with refused("undo_file_changed"):
        undo.undo_arrival(session, SAM, arrival.id)

    assert snapshot(tmp) == before and [item.state for item in arrival.items] == ["organized", "organized"]


# --- who may undo ----------------------------------------------------------------------------------------------------


def test_a_member_may_undo_their_own_upload_an_admin_anything_and_another_member_nothing(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)

    with refused("undo_admin_only") as why:
        undo.undo_copy(session, OTHER, item.copy_id)
    with refused("undo_admin_only"):
        undo.undo_arrival(session, OTHER, arrival.id)
    assert "can be undone only by an admin" in why.refusal.detail and why.refusal.status == 403
    assert item.state == "organized" and not undo.may_undo_copy(session, OTHER, session.get(Copy, item.copy_id))
    assert undo.may_undo_copy(session, SAM, session.get(Copy, item.copy_id))
    undo.undo_copy(session, ADMIN, item.copy_id)  # somebody else's, but an admin
    assert item.state == "in_review"


# --- the pages and the API -------------------------------------------------------------------------------------------


@pytest.fixture
def house(library, add_member, sign_in, csrf_token):
    app, session, tmp = library
    add_member(app, "Sam", role="member")
    add_member(app, "Eve", role="member")
    clients = {}
    for name in ("Sam", "Eve"):
        clients[name] = app.test_client()
        assert sign_in(clients[name], name).status_code == 303

    def make_key(label, scope):
        token = csrf_token(clients["Sam"], "/account")
        clients["Sam"].post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope,
                                                   "expiry": "never"})
        return KEY_SHAPE.findall(clients["Sam"].get("/account").get_data(as_text=True))[-1]

    return app, clients, tmp, make_key("writer", "read_write"), make_key("reader", "read_only")


def text(response) -> str:
    import html

    return html.unescape(response.get_data(as_text=True))


def upload_as(client, csrf_token, data):
    return client.post("/upload", data={"csrf_token": csrf_token(client, "/upload"), "kind": "book",
                                        "files": [(io.BytesIO(data), "kings.epub")]},
                       content_type="multipart/form-data")


def test_only_the_member_who_brought_a_copy_is_offered_the_button_and_pressing_it_takes_it_back(house, csrf_token):
    app, clients, tmp, _, _ = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))

    assert "Take it back out of the library" in text(clients["Sam"].get("/media/1"))
    assert "Take it back out of the library" not in text(clients["Eve"].get("/media/1"))
    assert "Take this back out of the library" in text(clients["Sam"].get("/activity"))
    assert "Take this back out of the library" not in text(clients["Eve"].get("/activity"))

    forbidden = clients["Eve"].post("/copies/1/undo", data={"csrf_token": csrf_token(clients["Eve"], "/activity")})
    assert "can be undone only by an admin" in text(clients["Eve"].get(forbidden.headers["Location"]))
    assert library_file(tmp).exists()

    done = clients["Sam"].post("/copies/1/undo", data={"csrf_token": csrf_token(clients["Sam"], "/media/1")})
    assert "Took “kings” back out of the library" in text(clients["Sam"].get(done.headers["Location"]))
    assert not library_file(tmp).exists() and "No copy is held" in text(clients["Sam"].get("/media/1"))
    assert "Take it back out" not in text(clients["Sam"].get("/media/1"))


def test_a_refused_undo_is_said_on_the_page_in_the_reasons_words(house, csrf_token):
    app, clients, tmp, _, _ = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))
    library_file(tmp).write_bytes(b"changed")

    refusal = clients["Sam"].post("/arrivals/1/undo", data={"csrf_token": csrf_token(clients["Sam"], "/activity")})

    assert "has changed since it was moved" in text(clients["Sam"].get(refusal.headers["Location"]))
    assert library_file(tmp).exists()


def test_the_api_undoes_a_copy_and_an_arrival_with_a_read_write_key_and_refuses_the_rest(house, csrf_token):
    app, clients, tmp, writer, reader = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))
    upload_as(clients["Sam"], csrf_token, epub("Other Book", ("Somebody",)))
    call = lambda key, path: app.test_client().post(path, headers={"Authorization": f"Bearer {key}"})  # noqa: E731

    assert call(reader, "/api/v1/copies/1/undo").status_code == 403
    assert call("la_bad", "/api/v1/copies/1/undo").status_code == 401
    copy = call(writer, "/api/v1/copies/1/undo").get_json()
    assert (copy["state"], copy["reason_code"], copy["copy_id"]) == ("in_review", "review_undone", None)
    assert call(writer, "/api/v1/copies/1/undo").get_json()["reason"] == "copy_not_found"
    arrival = call(writer, "/api/v1/arrivals/2/undo").get_json()
    assert [item["state"] for item in arrival["items"]] == ["in_review"]
    assert call(writer, "/api/v1/arrivals/2/undo").get_json()["reason"] == "undo_not_placed"
    assert call(writer, "/api/v1/arrivals/99/undo").status_code == 404
    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]
    assert {"/api/v1/arrivals/{arrival_id}/undo", "/api/v1/copies/{copy_id}/undo"} <= set(paths)


@pytest.mark.parametrize("size, shown", [
    (0, "0 bytes"), (999, "999 bytes"), (1000, "1.0 KB"), (48_000, "48.0 KB"), (1_500_000, "1.5 MB"),
    (2_100_000_000, "2.1 GB"), (5_000_000_000_000, "5000.0 GB")])
def test_sizes_are_shown_the_way_a_person_reads_them(size, shown):
    from libraryassembler.ui import file_size

    assert file_size(size) == shown
