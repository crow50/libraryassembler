"""Removing a copy to the recycle area and restoring it (#189, spec 4.10).

The ticket's tests: remove then restore gives back the same files at the same paths with the same hashes; a crash
between the move and the commit recovers on the next start; a removed copy is gone from the library pages and present
in the recycle list; retention purges as leftovers do. Files are real, in a temporary folder; the "crash" is a
``BaseException`` raised after (or instead of) a file's move, with the session rolled back as a dead process would.
"""
from __future__ import annotations

import errno
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import io
import re

from libraryassembler import workers
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import identify, organize, recovery, recycle, service, undo
from libraryassembler.ingestion.models import Item
from libraryassembler.library.models import Copy, Media, Part, RecycledCopy
from libraryassembler.provenance import Activity, Derivation, Entity, JournalEntry, history
from libraryassembler.provenance.vocabulary import ActivityKind, EntityKind, Through
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

from test_identification import epub, mp3
from test_placement import ADMIN, KINGS, SAM, SANDERSON, arrive
from test_undo import OTHER, library_file, placed_book, refused

LIBRARY = identify.library_acting(Through.BACKGROUND)
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


@pytest.fixture
def library(make_ready_app, tmp_path):
    """Two roots, as for the placement tests, and a session."""
    app = make_ready_app("recycle")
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


@pytest.fixture
def house(library, add_member, sign_in, csrf_token):
    """Sam and Eve signed in, and an API key each of two scopes made by Sam."""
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


class Crash(BaseException):
    """A power cut: not an error the code may catch."""


def held(folder: Path) -> dict[str, bytes]:
    """Every file of a root, by relative path, leaving out the library's own working folder."""
    return {str(path.relative_to(folder)): path.read_bytes() for path in sorted(folder.rglob("*"))
            if path.is_file() and ".libraryassembler" not in path.parts}


def snapshot(tmp: Path) -> dict[Path, bytes]:
    """Every file under the test's folder and what is in it, leaving out the database, which is not the library's."""
    return {path: path.read_bytes() for path in tmp.rglob("*") if path.is_file() and ".db" not in path.name}


def recycle_area(tmp: Path, kind: str = "books") -> Path:
    return tmp / kind / ".libraryassembler" / "recycle"


def audiobook(session, tmp, **extra):
    parts = {f"Dune/Part {n}.mp3": mp3(tmp, TALB="Dune", TIT2=str(n), TPE1="Frank Herbert") for n in (1, 2, 3)}
    parts["Dune/cover.jpg"] = b"\xff\xd8 cover"
    parts["Dune/notes.txt"] = b"liner notes"
    parts.update(extra)
    arrival = arrive(session, "audiobook", parts)
    return arrival, arrival.items[0]


def part_rows(session, copy_id):
    return [(part.position, part.path, part.size, part.content_hash)
            for part in session.scalars(select(Part).where(Part.copy_id == copy_id).order_by(Part.position))]


# --- remove, then restore --------------------------------------------------------------------------------------------


def test_removing_a_copy_moves_its_files_to_the_recycle_area_and_it_is_no_longer_held(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    media_id, copy_id = item.media_id, item.copy_id
    on_disk = held(tmp / "books")

    recycled = recycle.remove_copy(session, SAM, copy_id)

    kept = recycle_area(tmp) / str(recycled.id)
    assert held(tmp / "books") == {}  # the library folders are gone with it
    assert {path.name: path.read_bytes() for path in kept.iterdir()} == {
        name.rsplit("/", 1)[-1]: data for name, data in on_disk.items()}
    assert recycled.state == "recycled" and recycled.copy_id == copy_id and recycled.media_id == media_id
    assert recycled.recycle_path == str(kept)
    assert session.get(Copy, copy_id) is None and session.scalar(select(func.count(Part.id))) == 0
    assert session.get(Media, media_id).copies == []  # "not held"
    assert (item.state, item.copy_id) == ("removed", None) and item.media_id == media_id
    assert [(file["role"], file["path"]) for file in recycled.files] == [
        ("part", f"{KINGS} - {SANDERSON}.epub"), ("sidecar", "metadata.opf")]


def test_restoring_gives_back_the_same_files_at_the_same_paths_with_the_same_hashes(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    before_files = held(tmp / "books")
    copy = session.get(Copy, item.copy_id)
    before_parts = part_rows(session, copy.id)
    before_copy = (copy.format, copy.folder, copy.state, copy.source, copy.added_at)
    recycled = recycle.remove_copy(session, SAM, copy.id)

    again = recycle.restore(session, SAM, recycled.id)

    assert held(tmp / "books") == before_files
    assert again is recycled and (recycled.state, recycled.restored_copy_id is not None) == ("restored", True)
    back = session.get(Copy, recycled.restored_copy_id)
    assert (back.format, back.folder, back.state, back.source, back.added_at) == before_copy
    assert part_rows(session, back.id) == [(position, path, size, digest) for position, path, size, digest
                                           in before_parts]
    assert session.get(Media, item.media_id).copies == [back]  # held again
    assert not recycle_area(tmp).exists() or list(recycle_area(tmp).iterdir()) == []


def test_an_audiobook_comes_back_part_by_part_in_order_with_what_travelled_with_it(library):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    folder = tmp / "audio" / "Frank Herbert" / "Dune"
    before_files, before_parts = held(tmp / "audio"), part_rows(session, item.copy_id)
    assert {"cover.jpg", "notes.txt", "metadata.opf"} <= {path.name for path in folder.iterdir()}

    recycled = recycle.remove_copy(session, SAM, item.copy_id)

    assert held(tmp / "audio") == {}
    assert sorted((file["role"], file["path"]) for file in recycled.files) == [
        ("extra", "cover.jpg"), ("extra", "notes.txt"), ("part", "Part 1.mp3"), ("part", "Part 2.mp3"),
        ("part", "Part 3.mp3"), ("sidecar", "metadata.opf")]
    recycle.restore(session, SAM, recycled.id)

    assert held(tmp / "audio") == before_files
    assert part_rows(session, recycled.restored_copy_id) == before_parts


def test_a_file_the_household_put_in_the_folder_stays_where_it_is(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    mine = tmp / "books" / SANDERSON / KINGS / "my notes.txt"
    mine.write_text("mine")

    recycled = recycle.remove_copy(session, SAM, item.copy_id)

    assert held(tmp / "books") == {f"{SANDERSON}/{KINGS}/my notes.txt": b"mine"}
    assert all(file["path"] != "my notes.txt" for file in recycled.files)
    recycle.restore(session, SAM, recycled.id)
    assert library_file(tmp).exists() and mine.read_text() == "mine"


def test_a_copy_that_is_removed_twice_over_keeps_what_travelled_with_it(library):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    before_files = held(tmp / "audio")
    first = recycle.remove_copy(session, SAM, item.copy_id)
    recycle.restore(session, SAM, first.id)

    second = recycle.remove_copy(session, SAM, first.restored_copy_id)
    recycle.restore(session, SAM, second.id)

    assert {file["path"] for file in second.files} == {file["path"] for file in first.files}
    assert held(tmp / "audio") == before_files


def test_the_spine_says_what_happened_and_the_new_copy_derives_from_the_old(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    old_copy = item.copy_id
    recycled = recycle.remove_copy(session, SAM, old_copy)
    recycle.restore(session, SAM, recycled.id)

    copy_lines = [line.kind for line in history.copy_history(session, old_copy).items]
    media_lines = [line.kind for line in history.media_history(session, item.media_id).items]
    assert {ActivityKind.COPY_REMOVED.value, ActivityKind.MOVE.value} <= set(copy_lines)
    assert {ActivityKind.COPY_REMOVED.value, ActivityKind.COPY_RESTORED.value} <= set(media_lines)
    old = session.scalar(select(Entity).where(Entity.kind == EntityKind.COPY.value,
                                              Entity.subject_id == str(old_copy)))
    removal = session.get(Activity, recycled.removed_activity_id)
    assert old.invalidated_by_id == removal.id and removal.outcome == "succeeded"
    new = session.scalar(select(Entity).where(Entity.generated_by_id == recycled.restored_activity_id,
                                              Entity.kind == EntityKind.COPY.value))
    assert new.subject_id == str(recycled.restored_copy_id) and new.attributes["restored_from"] == recycled.id
    derived = session.scalar(select(Derivation).where(Derivation.generated_entity_id == new.id))
    assert session.get(Entity, derived.used_entity_id).kind == EntityKind.RECYCLED_COPY.value
    moves = session.scalars(select(JournalEntry).order_by(JournalEntry.activity_id)).all()
    assert [entry.state for entry in moves] == ["done"] * len(moves) and len(moves) == 1 + 2 + 2


def test_getting_it_again_is_asked_for_and_the_answer_defaults_to_no(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    other = arrive(session, "book", {"b.epub": epub("Another", ("Somebody",))}).items[0]

    recycle.remove_copy(session, SAM, item.copy_id)
    recycle.remove_copy(session, SAM, other.copy_id, get_it_again=True)

    assert session.get(Media, item.media_id).wanted is False
    assert session.get(Media, other.media_id).wanted is True


# --- who may, and what is refused ------------------------------------------------------------------------------------


def test_the_member_who_brought_a_copy_in_and_an_admin_may_remove_and_restore_it_and_nobody_else(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy = session.get(Copy, item.copy_id)
    assert recycle.may_remove(session, SAM, copy) and recycle.may_remove(session, ADMIN, copy)
    assert not recycle.may_remove(session, OTHER, copy)

    with refused("recycle_admin_only") as why:
        recycle.remove_copy(session, OTHER, copy.id)
    assert why.refusal.status == 403 and "for an admin, or for the member who brought the copy in" in why.refusal.detail
    assert library_file(tmp).exists() and session.get(Copy, copy.id) is not None

    recycled = recycle.remove_copy(session, ADMIN, copy.id)  # an admin, though somebody else brought it
    assert recycle.may_restore(SAM, recycled) and not recycle.may_restore(OTHER, recycled)
    with refused("recycle_admin_only"):
        recycle.restore(session, OTHER, recycled.id)
    recycle.restore(session, SAM, recycled.id)  # the one who brought it, though an admin removed it
    assert library_file(tmp).exists()


def test_what_is_not_a_held_copy_is_refused(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy = session.get(Copy, item.copy_id)

    with refused("copy_not_found") as missing:
        recycle.remove_copy(session, SAM, 999)
    assert missing.refusal.status == 404
    copy.state = "failed"
    with refused("recycle_copy_not_organized") as unsettled:
        recycle.remove_copy(session, SAM, copy.id)
    assert unsettled.refusal.status == 409 and "failed" in unsettled.refusal.detail
    assert library_file(tmp).exists()


def test_a_copy_cannot_be_removed_twice(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy_id = item.copy_id
    recycle.remove_copy(session, SAM, copy_id)

    with refused("copy_not_found"):
        recycle.remove_copy(session, SAM, copy_id)
    assert session.scalar(select(func.count(RecycledCopy.id))) == 1


def test_a_part_that_is_not_where_the_library_put_it_refuses_the_removal_and_nothing_moves(library):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    (tmp / "audio" / "Frank Herbert" / "Dune" / "Part 2.mp3").unlink()
    before = snapshot(tmp)

    with refused("recycle_file_missing") as why:
        recycle.remove_copy(session, SAM, item.copy_id)

    assert why.refusal.status == 409 and "Part 2.mp3" in why.refusal.detail
    assert snapshot(tmp) == before and session.scalar(select(func.count(RecycledCopy.id))) == 0
    assert session.get(Copy, item.copy_id).state == "organized"


def test_restoring_is_refused_with_a_reason_when_the_place_is_taken_and_nothing_moves(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    recycled = recycle.remove_copy(session, SAM, item.copy_id)
    library_file(tmp).parent.mkdir(parents=True)
    library_file(tmp).write_bytes(b"somebody put another file here")
    before = snapshot(tmp)

    with refused("restore_place_taken") as why:
        recycle.restore(session, SAM, recycled.id)

    assert why.refusal.status == 409 and f"{KINGS} - {SANDERSON}.epub" in why.refusal.detail
    assert snapshot(tmp) == before and recycled.state == "recycled"
    library_file(tmp).unlink()  # the place is free again, and it can be tried again
    recycle.restore(session, SAM, recycled.id)
    assert recycled.state == "restored"


def test_restoring_is_refused_when_a_file_no_longer_matches_its_hash_and_nothing_moves(library):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    recycled = recycle.remove_copy(session, SAM, item.copy_id)
    kept = Path(recycled.recycle_path)
    (kept / "Part 2.mp3").write_bytes(b"edited while it waited")
    before = snapshot(tmp)

    with refused("restore_file_changed") as why:
        recycle.restore(session, SAM, recycled.id)
    assert why.refusal.status == 409 and "Part 2.mp3" in why.refusal.detail and snapshot(tmp) == before

    (kept / "Part 2.mp3").unlink()  # a file that is gone is refused the same way
    with refused("restore_file_changed"):
        recycle.restore(session, SAM, recycled.id)
    assert held(tmp / "audio") == {} and recycled.state == "recycled"


def test_a_copy_restored_already_or_gone_cannot_be_restored_and_says_so(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    recycled = recycle.remove_copy(session, SAM, item.copy_id)
    recycle.restore(session, SAM, recycled.id)

    with refused("recycle_not_restorable") as again:
        recycle.restore(session, SAM, recycled.id)
    assert again.refusal.status == 409 and "already restored" in again.refusal.detail
    with refused("recycle_not_found") as nothing:
        recycle.restore(session, SAM, 999)
    assert nothing.refusal.status == 404
    with refused("recycle_not_found"):
        recycle.restore_copy(session, SAM, 999)
    with refused("recycle_not_restorable"):
        recycle.restore_copy(session, SAM, recycled.copy_id)


def test_restoring_by_the_id_the_copy_had_finds_the_one_waiting(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy_id = item.copy_id
    first = recycle.remove_copy(session, SAM, copy_id)

    done = recycle.restore_copy(session, SAM, copy_id)

    assert done is first and first.state == "restored"


# --- a failure part way ----------------------------------------------------------------------------------------------


def test_a_removal_that_fails_part_way_puts_back_what_it_moved_and_says_why(library, monkeypatch):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    before = held(tmp / "audio")
    real, calls = organize.perform, []

    def perform(move, method, remove_source, temp, expected):
        calls.append(move.relative)
        if len(calls) == 3:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(move, method, remove_source, temp, expected)

    monkeypatch.setattr(organize, "perform", perform)

    with pytest.raises(Exception) as caught:
        recycle.remove_copy(session, SAM, item.copy_id)
    monkeypatch.undo()

    assert caught.value.code == "ingest_destination_unworkable" and caught.value.status == 500
    assert held(tmp / "audio") == before  # the two that moved went back
    [recycled] = session.scalars(select(RecycledCopy)).all()
    assert (recycled.state, recycled.reason_code) == ("failed", "ingest_destination_unworkable")
    assert session.get(Copy, item.copy_id).state == "organized" and item.state == "organized"
    assert recycle.sentence(recycled) and "No space left" in recycle.sentence(recycled)
    assert session.get(Activity, recycled.removed_activity_id).outcome == "failed"


# --- a crash ---------------------------------------------------------------------------------------------------------


def crash_at(monkeypatch, nth, *, after_move):
    """Stop dead at the nth file move of a removal or restore: before the file is touched, or just after."""
    real, calls = organize.perform, []

    def perform(move, method, remove_source, temp, expected):
        calls.append(move.relative)
        if len(calls) == nth:
            if after_move:
                real(move, method, remove_source, temp, expected)
            raise Crash
        real(move, method, remove_source, temp, expected)

    monkeypatch.setattr(organize, "perform", perform)


def restart(session):
    """What the next start does: settle the moves, then the removals and restores."""
    session.rollback()
    recovery.recover(session)
    outcomes = recycle.recover(session, LIBRARY)
    session.commit()  # the start-up scope commits what recovery settled
    return outcomes


def test_a_crash_between_the_last_move_and_the_commit_is_settled_on_the_next_start(library, monkeypatch):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    copy_id = item.copy_id
    crash_at(monkeypatch, 2, after_move=True)  # the epub and the sidecar: the second is moved, nothing is committed

    with pytest.raises(Crash):
        recycle.remove_copy(session, SAM, copy_id)
    monkeypatch.undo()
    session.rollback()
    assert held(tmp / "books") == {}  # both files have left the library...
    assert session.get(Copy, copy_id).state == "removing"  # ...and the books say the copy is still there

    outcomes = restart(session)

    [recycled] = session.scalars(select(RecycledCopy)).all()
    assert outcomes == [(recycled.id, "done")] and recycled.state == "recycled"
    assert session.get(Copy, copy_id) is None and item.state == "removed"
    assert sorted(path.name for path in Path(recycled.recycle_path).iterdir()) == [
        f"{KINGS} - {SANDERSON}.epub", "metadata.opf"]
    assert session.get(Activity, recycled.removed_activity_id).outcome == "succeeded"
    assert all(entry.state == "done" for entry in session.scalars(select(JournalEntry)))
    recycle.restore(session, SAM, recycled.id)  # and it can be brought back
    assert library_file(tmp).exists()


def test_a_crash_half_way_through_the_files_is_carried_on_from_where_it_stopped(library, monkeypatch):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    before = held(tmp / "audio")
    crash_at(monkeypatch, 3, after_move=False)  # two files are in the recycle area, the others are not

    with pytest.raises(Crash):
        recycle.remove_copy(session, SAM, item.copy_id)
    monkeypatch.undo()

    outcomes = restart(session)

    [recycled] = session.scalars(select(RecycledCopy)).all()
    assert outcomes == [(recycled.id, "done")] and held(tmp / "audio") == {}
    recycle.restore(session, SAM, recycled.id)
    assert held(tmp / "audio") == before


def test_a_crash_before_any_file_moved_still_completes_the_removal_that_was_asked_for(library, monkeypatch):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    crash_at(monkeypatch, 1, after_move=False)

    with pytest.raises(Crash):
        recycle.remove_copy(session, SAM, item.copy_id)
    monkeypatch.undo()
    assert library_file(tmp).exists()

    [(_, what)] = restart(session)

    assert what == "done" and not library_file(tmp).exists()


def test_a_file_in_both_places_after_a_crash_is_a_doubt_so_nothing_is_moved_or_deleted(library, monkeypatch):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    crash_at(monkeypatch, 1, after_move=False)
    with pytest.raises(Crash):
        recycle.remove_copy(session, SAM, item.copy_id)
    monkeypatch.undo()
    session.rollback()
    [recycled] = session.scalars(select(RecycledCopy)).all()
    in_recycle = Path(recycled.recycle_path) / f"{KINGS} - {SANDERSON}.epub"
    in_recycle.parent.mkdir(parents=True, exist_ok=True)
    in_recycle.write_bytes(b"a different file")
    before = snapshot(tmp)

    outcomes = restart(session)

    assert outcomes == [(recycled.id, "failed")] and snapshot(tmp) == before
    assert (recycled.state, recycled.reason_code) == ("failed", "attention_ambiguous_recovery")
    assert "attention_ambiguous_recovery" == recycled.reason_code and recycled.reason_details["source"]
    assert session.get(Copy, item.copy_id).state == "failed"
    assert session.get(Activity, recycled.removed_activity_id).outcome == "failed"
    assert restart(session) == []  # and it is not looked at again


def test_a_file_in_neither_place_after_a_crash_is_a_doubt_too(library, monkeypatch):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    crash_at(monkeypatch, 1, after_move=False)
    with pytest.raises(Crash):
        recycle.remove_copy(session, SAM, item.copy_id)
    monkeypatch.undo()
    library_file(tmp).unlink()

    [(_, what)] = restart(session)

    assert what == "failed"


def test_a_crash_while_restoring_is_settled_the_same_way(library, monkeypatch):
    app, session, tmp = library
    arrival, item = audiobook(session, tmp)
    before = held(tmp / "audio")
    recycled = recycle.remove_copy(session, SAM, item.copy_id)
    crash_at(monkeypatch, 3, after_move=True)

    with pytest.raises(Crash):
        recycle.restore(session, SAM, recycled.id)
    monkeypatch.undo()
    session.rollback()
    assert recycled.state == "restoring" and session.scalar(select(func.count(Copy.id))) == 0

    outcomes = restart(session)

    assert outcomes == [(recycled.id, "done")] and recycled.state == "restored"
    assert held(tmp / "audio") == before
    assert part_rows(session, recycled.restored_copy_id)[0][1] == "Part 1.mp3"
    assert session.get(Activity, recycled.restored_activity_id).outcome == "succeeded"


def test_a_server_that_starts_settles_a_cut_short_removal(library, monkeypatch):
    from libraryassembler import asgi

    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    crash_at(monkeypatch, 2, after_move=True)
    with pytest.raises(Crash):
        recycle.remove_copy(session, SAM, item.copy_id)
    monkeypatch.undo()
    session.rollback()

    asgi._recover(app)

    session.expire_all()
    [recycled] = session.scalars(select(RecycledCopy)).all()
    assert recycled.state == "recycled" and session.scalar(select(func.count(Copy.id))) == 0


# --- retention -------------------------------------------------------------------------------------------------------


def removed_long_ago(session, tmp, days=20):
    arrival, item = placed_book(session, tmp)
    recycled = recycle.remove_copy(session, SAM, item.copy_id)
    recycled.removed_at = NOW - timedelta(days=days)
    session.flush()
    return item, recycled


def test_after_the_retention_period_the_files_are_deleted_and_the_record_stays(library):
    app, session, tmp = library
    item, recycled = removed_long_ago(session, tmp, days=20)
    kept = Path(recycled.recycle_path)
    assert kept.exists()

    assert recycle.purge(session, LIBRARY, NOW - timedelta(days=10)) == 0  # 14 days is the default: not yet
    assert kept.exists() and recycled.state == "recycled"
    assert recycle.purge(session, LIBRARY, NOW) == 1

    assert not kept.exists() and recycle_area(tmp).is_dir()
    assert (recycled.state, recycled.purged_at) == ("purged", NOW)
    assert session.get(RecycledCopy, recycled.id).files  # the record that the copy existed
    assert session.scalar(select(func.count(Copy.id))) == 0
    purges = [line.kind for line in history.media_history(session, item.media_id).items]
    assert ActivityKind.COPY_PURGED.value in purges
    with refused("recycle_not_restorable") as gone:
        recycle.restore(session, SAM, recycled.id)
    assert "deleted when the retention period ended" in gone.refusal.detail


def test_keep_never_deletes_and_delete_now_deletes_at_the_next_sweep_and_the_days_are_the_households(library):
    app, session, tmp = library
    item, recycled = removed_long_ago(session, tmp, days=400)
    settings.change(session, ADMIN, {"retention_mode": "keep"})
    assert recycle.purge(session, LIBRARY, NOW) == 0 and Path(recycled.recycle_path).exists()
    assert recycle.retention_note(session, recycled) == "kept until you delete it"

    settings.change(session, ADMIN, {"retention_mode": "days", "retention_days": 500})
    assert recycle.purge(session, LIBRARY, NOW) == 0
    assert recycle.retention_note(session, recycled).startswith("kept until ")

    settings.change(session, ADMIN, {"retention_mode": "delete_now"})
    assert "deletes it at the next sweep" in recycle.retention_note(session, recycled)
    assert recycle.purge(session, LIBRARY, NOW) == 1 and not Path(recycled.recycle_path).exists()


def test_a_purge_deletes_only_the_files_the_record_names_inside_the_recycle_area(library):
    app, session, tmp = library
    item, recycled = removed_long_ago(session, tmp)
    stranger = Path(recycled.recycle_path) / "somebody else's file.txt"
    stranger.write_text("not ours")

    recycle.purge(session, LIBRARY, NOW)

    assert stranger.read_text() == "not ours" and recycled.state == "purged"  # the folder stays with it


def test_a_record_that_points_outside_the_recycle_area_is_never_purged(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    recycled = recycle.remove_copy(session, SAM, item.copy_id)
    recycled.removed_at = NOW - timedelta(days=99)
    safe = tmp / "books" / "Somebody" / "Book"
    safe.mkdir(parents=True)
    for entry in recycled.files:
        (safe / entry["path"]).write_bytes(b"a library file")
    recycled.recycle_path = str(safe)

    assert recycle.purge(session, LIBRARY, NOW, everything=True) == 0

    assert sorted(path.name for path in safe.iterdir()) == sorted(entry["path"] for entry in recycled.files)
    assert recycled.state == "recycled"


def test_the_background_worker_purges_recycled_copies_when_it_ticks(library):
    app, session, tmp = library
    item, recycled = removed_long_ago(session, tmp, days=60)
    session.commit()
    recycled_id = recycled.id

    done = workers.tick(app, workers.dropfolder.Watcher(), now=1.0, wall=NOW)

    session.expire_all()
    assert done["recycled_purged"] == 1 and session.get(RecycledCopy, recycled_id).state == "purged"


# --- what the rest of the library makes of it ------------------------------------------------------------------------


def test_a_removed_copys_arrival_is_complete_and_cannot_be_taken_back_again(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    recycle.remove_copy(session, SAM, item.copy_id)

    assert service.is_complete(arrival) and not undo.may_undo_arrival(session, SAM, arrival)
    with refused("undo_not_placed"):
        undo.undo_arrival(session, SAM, arrival.id)


def test_the_same_files_arriving_again_after_a_removal_are_a_new_copy_and_block_the_restore(library):
    app, session, tmp = library
    data = epub(KINGS, (SANDERSON,))
    first = arrive(session, "book", {"kings.epub": data}).items[0]
    recycled = recycle.remove_copy(session, SAM, first.copy_id)

    second = arrive(session, "book", {"kings.epub": data}).items[0]

    assert second.state == "organized" and library_file(tmp).exists()
    with refused("restore_place_taken"):
        recycle.restore(session, SAM, recycled.id)


def test_the_leftovers_sweep_does_not_treat_a_removed_item_as_waiting(library):
    from libraryassembler.ingestion import leftovers

    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    recycle.remove_copy(session, SAM, item.copy_id)
    (Path(arrival.origin) / "left over.txt").write_text("x")

    swept = leftovers.sweep(session, NOW)

    assert [(one.arrival_id, one.files) for one in swept] == [(arrival.id, 1)]
    assert session.get(Item, item.id).state == "removed"


# --- the pages -------------------------------------------------------------------------------------------------------


def test_the_media_page_offers_the_button_to_the_one_who_brought_it_and_the_recycle_page_lists_it(house, csrf_token):
    app, clients, tmp, _, _ = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))

    assert "Remove this copy" in text(clients["Sam"].get("/media/1"))
    assert "Remove this copy" not in text(clients["Eve"].get("/media/1"))
    forbidden = clients["Eve"].post("/copies/1/remove", data={"csrf_token": csrf_token(clients["Eve"], "/activity"),
                                                              "media_id": "1"})
    assert "for an admin, or for the member who brought the copy in" in text(
        clients["Eve"].get(forbidden.headers["Location"]))
    assert library_file(tmp).exists()

    done = clients["Sam"].post("/copies/1/remove", data={"csrf_token": csrf_token(clients["Sam"], "/media/1"),
                                                         "media_id": "1"})
    said = text(clients["Sam"].get(done.headers["Location"]))
    assert "to the recycle area" in said and "kept until" in said
    page = text(clients["Sam"].get("/media/1"))
    assert "No copy is held" in page and "not held" in page and "In the recycle area" in page
    assert "Remove this copy" not in page
    assert not library_file(tmp).exists() and held(tmp / "books") == {}

    listing = text(clients["Eve"].get("/recycle"))
    assert "The Way of Kings" in listing and "was in" in listing
    assert "Restore it" not in listing  # Eve did not bring it
    assert "Restore it" in text(clients["Sam"].get("/recycle"))


def test_restoring_on_the_page_brings_the_copy_back_and_a_refusal_is_said_in_words(house, csrf_token):
    app, clients, tmp, _, _ = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))
    clients["Sam"].post("/copies/1/remove", data={"csrf_token": csrf_token(clients["Sam"], "/media/1"),
                                                  "media_id": "1"})
    library_file(tmp).parent.mkdir(parents=True)
    library_file(tmp).write_bytes(b"taken")

    refused_post = clients["Sam"].post("/recycle/1/restore",
                                       data={"csrf_token": csrf_token(clients["Sam"], "/recycle")})
    assert "is now taken, so the copy was not restored" in text(clients["Sam"].get(refused_post.headers["Location"]))
    library_file(tmp).unlink()

    done = clients["Sam"].post("/recycle/1/restore", data={"csrf_token": csrf_token(clients["Sam"], "/recycle")})
    assert "Restored the epub copy" in text(clients["Sam"].get(done.headers["Location"]))
    page = text(clients["Sam"].get("/media/1"))
    assert "In the recycle area" not in page and "Remove this copy" in page
    assert library_file(tmp).exists()
    assert "Nothing is in the recycle area" in text(clients["Sam"].get("/recycle"))


def test_get_it_again_on_the_page_is_a_box_that_is_off_until_it_is_ticked(house, csrf_token):
    app, clients, tmp, _, _ = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))
    page = text(clients["Sam"].get("/media/1"))
    assert 'name="get_it_again"' in page and 'name="get_it_again" checked' not in page

    clients["Sam"].post("/copies/1/remove", data={"csrf_token": csrf_token(clients["Sam"], "/media/1"),
                                                  "media_id": "1", "get_it_again": "on"})

    assert "wanted" in text(clients["Sam"].get("/media/1")).split("<h2>Where each field")[0]


# --- the API ---------------------------------------------------------------------------------------------------------


def test_the_api_removes_and_restores_a_copy_with_a_read_write_key_and_refuses_the_rest(house, csrf_token):
    app, clients, tmp, writer, reader = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))
    call = lambda method, key, path: getattr(app.test_client(), method)(  # noqa: E731
        path, headers={"Authorization": f"Bearer {key}"})

    assert call("delete", reader, "/api/v1/copies/1").status_code == 403
    assert call("delete", "la_bad", "/api/v1/copies/1").status_code == 401
    assert call("delete", writer, "/api/v1/copies/99").get_json()["reason"] == "copy_not_found"
    removed = call("delete", writer, "/api/v1/copies/1").get_json()
    assert (removed["state"], removed["copy_id"], removed["media_id"], removed["format"]) == ("recycled", 1, 1, "epub")
    assert [(file["role"], file["path"]) for file in removed["files"]] == [
        ("part", f"{KINGS} - {SANDERSON}.epub"), ("sidecar", "metadata.opf")]
    assert removed["goes_at"] and len(removed["files"][0]["sha256"]) == 64
    assert call("get", writer, "/api/v1/media/1").get_json()["held"] is False
    assert call("delete", writer, "/api/v1/copies/1").get_json()["reason"] == "copy_not_found"

    listed = call("get", reader, "/api/v1/recycle").get_json()
    assert [one["id"] for one in listed["items"]] == [1] and listed["items"][0]["state"] == "recycled"
    assert call("post", reader, "/api/v1/copies/1/restore").status_code == 403
    restored = call("post", writer, "/api/v1/copies/1/restore").get_json()
    media = call("get", writer, "/api/v1/media/1").get_json()
    assert restored["state"] == "restored" and restored["goes_at"] is None
    assert media["held"] is True and [copy["id"] for copy in media["copies"]] == [restored["restored_copy_id"]]
    again = call("post", writer, "/api/v1/copies/1/restore")
    assert (again.status_code, again.get_json()["reason"]) == (409, "recycle_not_restorable")
    assert call("post", writer, "/api/v1/copies/77/restore").status_code == 404
    assert library_file(tmp).exists()


def test_the_api_can_ask_for_the_media_to_be_wanted_again(house, csrf_token):
    app, clients, tmp, writer, _ = house
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))

    app.test_client().delete("/api/v1/copies/1?get_it_again=true", headers={"Authorization": f"Bearer {writer}"})

    media = app.test_client().get("/api/v1/media/1", headers={"Authorization": f"Bearer {writer}"}).get_json()
    assert media["wanted"] is True and media["held"] is False


def test_the_recycle_endpoints_are_in_the_openapi_document(house):
    app, *_ = house

    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert set(paths["/api/v1/copies/{copy_id}"]) == {"delete"}
    assert {"/api/v1/copies/{copy_id}/restore", "/api/v1/recycle"} <= set(paths)
