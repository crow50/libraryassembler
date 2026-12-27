"""Leftovers and their retention (#154, spec 4.8).

The ticket's tests: each kind of leftover is moved, listed and deleted on schedule, keep and delete-now behave, an
arrival with items still waiting keeps its files, and nothing outside a working folder is ever removed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from libraryassembler import workers
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import dropfolder, leftovers, service
from libraryassembler.ingestion.models import Leftover
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.settings import service as settings
from sqlalchemy import select

from test_identification import epub, mp3, named
from test_placement import arrive

SAM = Acting(Actor.member(1, "Sam"), Role.MEMBER, Through.WEB, 1)
ADMIN = Acting(Actor.member(99, "Setup"), Role.ADMIN, Through.WEB, 99)
T0 = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
OPF = (b'<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
       b"<dc:title>x</dc:title></metadata></package>")


@pytest.fixture
def library(make_ready_app, tmp_path):
    app = make_ready_app("leftovers")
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


def area(tmp, kind="books") -> Path:
    return tmp / kind / ".libraryassembler" / "leftovers"


def files_under(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def audiobook(session, tmp, **extra):
    parts = {f"Dune/{n}.mp3": mp3(tmp, TALB="Dune", TIT2=str(n), TPE1="Frank Herbert") for n in (1, 2)}
    parts.update(extra)
    return arrive(session, "audiobook", parts)


# --- what is a leftover, and where it goes ---------------------------------------------------------------------------


def test_the_evidence_and_the_extras_with_no_copy_are_set_aside_once_the_arrival_is_settled(library):
    app, session, tmp = library
    arrival = audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    origin = Path(arrival.origin)
    assert (origin / "Dune" / "metadata.opf").exists()  # evidence is not placed

    swept = leftovers.sweep(session, T0)

    assert [(one.arrival_id, one.files) for one in swept] == [(arrival.id, 1)]
    assert files_under(area(tmp, "audio")) == [f"{arrival.id}/Dune/metadata.opf"]
    assert not origin.exists()  # nothing else was in it, so the arrival's folder is tidied away
    [row] = leftovers.waiting(session)
    assert (row.relative, row.size, row.moved_at, row.deleted_at) == ("Dune/metadata.opf", len(OPF), T0, None)


def test_a_source_a_hardlink_or_copy_placement_kept_is_a_leftover_too(library):
    app, session, tmp = library
    settings.change(session, ADMIN, {"placement_upload": "copy"})
    arrival = arrive(session, "book", {"kings.epub": epub("The Way of Kings", ("Brandon Sanderson",))})
    assert (Path(arrival.origin) / "kings.epub").exists()

    leftovers.sweep(session, T0)

    assert files_under(area(tmp)) == [f"{arrival.id}/kings.epub"]
    assert (tmp / "books" / "Brandon Sanderson" / "The Way of Kings").is_dir()  # the placed copy is untouched


def test_an_arrival_with_items_still_waiting_keeps_every_file_the_waiting_items_need(library):
    app, session, tmp = library
    arrival = arrive(session, "book", {"good.epub": epub("Good", ("Author",)), "junk.epub": b"junk",
                                       "notes.txt": b"carried?"})
    # good is placed; junk waits in review; notes.txt rode with no copy (two copies in the folder)

    leftovers.sweep(session, T0)

    origin = Path(arrival.origin)
    assert (origin / "junk.epub").exists()  # a waiting item's file stays
    assert not (origin / "good.epub").exists()
    assert files_under(area(tmp)) == [f"{arrival.id}/notes.txt"]


def test_an_arrival_that_is_still_being_worked_on_is_not_swept(library):
    app, session, tmp = library
    arrival = service.receive_upload(session, SAM, "audiobook", named({
        "Dune/1.mp3": mp3(tmp, TALB="Dune", TPE1="F"), "Dune/metadata.opf": OPF}))  # queued, not yet identified

    assert leftovers.sweep(session, T0) == []
    assert (Path(arrival.origin) / "Dune" / "metadata.opf").exists()


def test_nothing_is_swept_twice_and_a_name_already_in_the_area_is_never_overwritten(library):
    app, session, tmp = library
    arrival = audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    leftovers.sweep(session, T0)
    assert leftovers.sweep(session, T0) == []
    target = area(tmp, "audio") / str(arrival.id) / "Dune" / "metadata.opf"
    assert target.read_bytes() == OPF

    origin = Path(arrival.origin)
    (origin / "Dune").mkdir(parents=True)
    (origin / "Dune" / "metadata.opf").write_bytes(b"a different file with the same name")
    leftovers.sweep(session, T0 + timedelta(minutes=5))

    assert target.read_bytes() == OPF and len(files_under(area(tmp, "audio"))) == 2


# --- retention -------------------------------------------------------------------------------------------------------


def test_a_leftover_is_deleted_when_the_retention_days_are_over_and_not_before(library):
    app, session, tmp = library
    arrival = audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    leftovers.sweep(session, T0)
    [row] = leftovers.waiting(session)

    assert leftovers.purge(session, T0 + timedelta(days=13, hours=23)) == 0 and files_under(area(tmp, "audio"))
    assert leftovers.goes_at(session, row) == T0 + timedelta(days=14)
    assert leftovers.purge(session, T0 + timedelta(days=14)) == 1

    assert files_under(area(tmp, "audio")) == [] and not (area(tmp, "audio") / str(arrival.id)).exists()
    assert row.deleted_at == T0 + timedelta(days=14) and leftovers.waiting(session) == []
    assert leftovers.purge(session, T0 + timedelta(days=30)) == 0  # not twice


def test_the_retention_days_are_the_households(library):
    app, session, tmp = library
    settings.change(session, ADMIN, {"retention_days": 2})
    audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    leftovers.sweep(session, T0)

    assert leftovers.purge(session, T0 + timedelta(days=1)) == 0
    assert leftovers.purge(session, T0 + timedelta(days=2)) == 1


def test_keep_never_deletes_by_age_but_an_admin_may_delete_everything_now(library):
    app, session, tmp = library
    settings.change(session, ADMIN, {"retention_mode": "keep"})
    audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    leftovers.sweep(session, T0)
    [row] = leftovers.waiting(session)

    assert leftovers.purge(session, T0 + timedelta(days=3650)) == 0 and leftovers.goes_at(session, row) is None
    assert leftovers.purge(session, T0 + timedelta(days=1), everything=True) == 1
    assert files_under(area(tmp, "audio")) == []


def test_delete_now_deletes_at_the_sweep_and_records_that_it_did(library):
    app, session, tmp = library
    settings.change(session, ADMIN, {"retention_mode": "delete_now"})
    arrival = audiobook(session, tmp, **{"Dune/metadata.opf": OPF})

    leftovers.sweep(session, T0)

    assert files_under(area(tmp, "audio")) == [] and not Path(arrival.origin).exists()
    [row] = session.scalars(select(Leftover)).all()
    assert row.deleted_at == T0 and leftovers.waiting(session) == []


# --- it only ever deletes inside a working folder --------------------------------------------------------------------


def test_a_leftover_row_pointing_outside_a_leftovers_area_is_never_deleted(library):
    app, session, tmp = library
    precious = tmp / "precious.txt"
    precious.write_text("mine")
    inside_root = tmp / "books" / "Some Author" / "Some Book.epub"
    inside_root.parent.mkdir(parents=True)
    inside_root.write_text("a held book")
    arrival = audiobook(session, tmp)
    for path in (precious, inside_root, tmp / "books" / ".libraryassembler" / "uploads" / "x"):
        session.add(Leftover(arrival_id=arrival.id, path=str(path), relative="x", size=1, moved_at=T0))
    session.flush()

    assert leftovers.purge(session, T0 + timedelta(days=100)) == 0
    assert leftovers.purge(session, T0, everything=True) == 0

    assert precious.read_text() == "mine" and inside_root.read_text() == "a held book"


def test_a_path_that_climbs_out_of_the_leftovers_area_is_not_followed(library):
    app, session, tmp = library
    outside = tmp / "books" / "held.epub"
    outside.write_text("a held book")
    arrival = audiobook(session, tmp)
    sneaky = tmp / "books" / ".libraryassembler" / "leftovers" / "1" / ".." / ".." / ".." / "held.epub"
    session.add(Leftover(arrival_id=arrival.id, path=str(sneaky), relative="x", size=1, moved_at=T0))
    session.flush()

    assert leftovers.purge(session, T0 + timedelta(days=100)) == 0 and outside.read_text() == "a held book"


def test_a_drop_folder_entry_never_has_anything_outside_the_library_swept(library):
    app, session, tmp = library
    (tmp / "drop").mkdir()
    settings.change(session, ADMIN, {"drop_folder": str(tmp / "drop")})
    (tmp / "drop" / "readme.rtf").write_text("not taken, not swept")
    arrival = audiobook(session, tmp, **{"Dune/metadata.opf": OPF})

    leftovers.sweep(session, T0)
    leftovers.purge(session, T0 + timedelta(days=100), everything=True)

    assert (tmp / "drop" / "readme.rtf").exists() and arrival.id


# --- the worker, the page ------------------------------------------------------------------------------------------


def test_the_worker_sweeps_and_purges_on_its_ticks(library):
    app, session, tmp = library
    audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    session.commit()

    done = workers.tick(app, dropfolder.Watcher(), 0)

    assert done["swept"] == 1 and done["purged"] == 0
    assert len(files_under(area(tmp, "audio"))) == 1


@pytest.fixture
def house(library, add_member, sign_in):
    app, session, tmp = library
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    clients = {}
    for name in ("Ana", "Sam"):
        clients[name] = app.test_client()
        assert sign_in(clients[name], name).status_code == 303
    return app, session, tmp, clients


def text(response) -> str:
    import html

    return html.unescape(response.get_data(as_text=True))


def test_the_activity_page_lists_leftovers_with_their_age_and_when_they_go(house):
    app, session, tmp, clients = house
    audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    leftovers.sweep(session, T0)
    session.commit()

    page = text(clients["Sam"].get("/activity"))

    assert "Leftovers" in page and "Dune/metadata.opf" in page and '<time datetime="2026-12-24' in page
    assert "deleted after" in page and '<time datetime="2027-01-07' in page
    assert "Delete them now" not in page and "Delete them now" in text(clients["Ana"].get("/activity"))


def test_only_an_admin_may_delete_the_leftovers_now(house, csrf_token):
    app, session, tmp, clients = house
    audiobook(session, tmp, **{"Dune/metadata.opf": OPF})
    leftovers.sweep(session, T0)
    session.commit()

    token = csrf_token(clients["Sam"], "/activity")
    refused = clients["Sam"].post("/leftovers/purge", data={"csrf_token": token})
    assert refused.status_code == 403 and len(files_under(area(tmp, "audio"))) == 1

    token = csrf_token(clients["Ana"], "/activity")
    done = clients["Ana"].post("/leftovers/purge", data={"csrf_token": token})
    assert "Deleted 1 leftover file." in text(clients["Ana"].get(done.headers["Location"]))
    assert files_under(area(tmp, "audio")) == []
