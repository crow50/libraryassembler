# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""Deleting a book for good (EJ, 28 Dec): it leaves the library and the Wanted list, and its files stay on disk unless the
box is ticked. Admin only. History keeps that it happened. The page, the confirmation and the API."""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.ingestion import recycle
from libraryassembler.ingestion.models import Item
from libraryassembler.library import delete, media as media_service, merge, series as series_service
from libraryassembler.library.models import Copy, Identifier, Media, Part, RecycledCopy, SeriesMembership, Series
from libraryassembler.provenance import Activity
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval.models import Grab, SearchStatus
from sqlalchemy import func, select

from test_placement import ADMIN, SAM
from test_recycle import library
from test_undo import library_file, placed_book

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def a_neighbour_file(tmp):
    """A file the household put in the book's folder itself: never the library's to delete."""
    path = library_file(tmp).parent / "my notes.txt"
    path.write_text("mine")
    return path


# --- the service -----------------------------------------------------------------------------------------------------


def test_delete_takes_the_book_out_and_leaves_every_file_on_disk_unless_the_box_is_ticked(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    media_id = item.media_id
    mine = a_neighbour_file(tmp)
    on_disk = sorted(path for path in (tmp / "books").rglob("*") if path.is_file() and ".libraryassembler" not in path.parts)
    assert library_file(tmp).exists() and on_disk

    done = delete.delete_media(session, ADMIN, media_id)
    session.flush()

    assert [(one.media_id, one.copies, one.files_deleted) for one in done] == [(media_id, 1, 0)]
    assert done[0].files_kept >= 1
    assert session.get(Media, media_id) is None
    assert (count(session, Copy), count(session, Part), count(session, Identifier)) == (0, 0, 0)
    assert sorted(path for path in (tmp / "books").rglob("*") if path.is_file() and ".libraryassembler" not in path.parts) == on_disk
    assert mine.exists()
    moved = session.get(Item, item.id)
    assert (moved.media_id, moved.copy_id, moved.state) == (None, None, "removed")


def test_with_the_box_ticked_the_librarys_files_go_and_the_households_own_stay(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    mine = a_neighbour_file(tmp)

    done = delete.delete_media(session, ADMIN, item.media_id, delete_files=True)

    assert done[0].files_deleted >= 1 and done[0].files_kept == 0
    assert not library_file(tmp).exists()
    assert mine.exists() and mine.read_text() == "mine"
    assert not [path for path in library_file(tmp).parent.glob("*.epub")]
    assert not [path for path in library_file(tmp).parent.glob("metadata.opf")]  # the sidecars the library wrote


def test_with_the_box_ticked_and_nothing_else_in_the_folder_the_folders_go_too(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    folder = library_file(tmp).parent

    delete.delete_media(session, ADMIN, item.media_id, delete_files=True)

    assert not folder.exists()
    assert (tmp / "books").is_dir()  # the root itself is never removed


def test_the_same_isbn_can_be_added_again_after_a_delete_and_the_series_stays_but_its_place_goes(library):
    app, session, tmp = library
    made = media_service.create_media(session, ADMIN, kind="book", title="Dune", authors=["Frank Herbert"])
    media_service.add_identifier(session, ADMIN, made.id, "isbn", "9780306406157")
    series_service.link(session, ADMIN, made.id, "Dune Chronicles", position=1)
    session.flush()
    series_id = session.scalar(select(SeriesMembership.series_id))

    delete.delete_media(session, ADMIN, made.id)
    session.flush()

    assert session.get(Series, series_id) is not None
    assert count(session, SeriesMembership) == 0
    again = media_service.create_media(session, ADMIN, kind="book", title="Dune", authors=["Frank Herbert"])
    media_service.add_identifier(session, ADMIN, again.id, "isbn", "9780306406157")  # was held by the deleted one


def _recycled(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    recycle.remove_copy(session, ADMIN, item.copy_id)
    session.flush()
    area = tmp / "books" / ".libraryassembler" / "recycle"
    files = [path for path in area.rglob("*") if path.is_file()]
    assert files
    return session, item.media_id, files


def test_a_recycled_copy_goes_with_the_book_and_its_files_stay_unless_the_box_is_ticked(library):
    session, media_id, files = _recycled(library)

    delete.delete_media(session, ADMIN, media_id)
    session.flush()

    assert count(session, RecycledCopy) == 0 and session.get(Media, media_id) is None
    assert all(path.exists() for path in files)


def test_a_recycled_copys_files_are_deleted_when_the_box_is_ticked(library):
    session, media_id, files = _recycled(library)

    done = delete.delete_media(session, ADMIN, media_id, delete_files=True)

    assert done[0].files_deleted == len(files)
    assert not any(path.exists() for path in files)


def test_only_an_admin_may_delete_and_nothing_changes_when_refused(library):
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)

    with pytest.raises(Refusal) as refused:
        delete.delete_media(session, SAM, item.media_id, delete_files=True)

    assert refused.value.code == "delete_admin_only" and library_file(tmp).exists()
    assert session.get(Media, item.media_id) is not None


def test_a_book_that_another_was_merged_into_and_a_merged_one_are_refused(library):
    app, session, tmp = library
    keep = media_service.create_media(session, ADMIN, kind="book", title="Dune", authors=["Frank Herbert"])
    loser = media_service.create_media(session, ADMIN, kind="book", title="Dune (2)", authors=["Frank Herbert"])
    merge.merge(session, ADMIN, loser.id, keep.id)
    session.flush()

    with pytest.raises(Refusal) as has:
        delete.delete_media(session, ADMIN, keep.id)
    with pytest.raises(Refusal) as merged:
        delete.delete_media(session, ADMIN, loser.id)

    assert has.value.code == "delete_has_merged" and merged.value.code == "media_merged"
    assert session.get(Media, keep.id) is not None and session.get(Media, loser.id) is not None


def test_the_other_format_of_the_same_work_goes_only_when_asked(library):
    app, session, tmp = library
    book = media_service.create_media(session, ADMIN, kind="book", title="Dune", authors=["Frank Herbert"])
    audio = media_service.create_media(session, ADMIN, kind="audiobook", title="Dune", authors=["Frank Herbert"])
    book.work = audio.work = "openlibrary:OL893415W"
    session.flush()

    plan = delete.preview(session, ADMIN, book.id)
    assert [other.id for other in plan.other_format] == [audio.id]
    delete.delete_media(session, ADMIN, book.id)
    session.flush()
    assert session.get(Media, audio.id) is not None

    again = media_service.create_media(session, ADMIN, kind="book", title="Dune", authors=["Frank Herbert"])
    again.work = "openlibrary:OL893415W"
    session.flush()
    done = delete.delete_media(session, ADMIN, again.id, also_other_format=True)
    session.flush()
    assert {one.kind for one in done} == {"book", "audiobook"}
    assert session.get(Media, audio.id) is None


def test_history_keeps_that_the_book_was_deleted_and_by_whom(library):
    app, session, tmp = library
    made = media_service.create_media(session, ADMIN, kind="book", title="Dune", authors=["Frank Herbert"])
    session.flush()

    delete.delete_media(session, ADMIN, made.id)
    session.flush()

    kinds = [row.kind for row in session.scalars(select(Activity))]
    assert "media_deleted" in kinds
    assert delete.sentence([delete.Deleted(1, "Dune", "book", 1, 0, 2)]).endswith("2 files stay on disk where they are.")
    assert delete.sentence([delete.Deleted(1, "Dune", "book", 1, 3, 0)]).endswith("3 files deleted from disk.")


# --- the page and the API --------------------------------------------------------------------------------------------


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def admin_house(library, add_member, sign_in, csrf_token):
    app, session, tmp = library
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303

    def make_key(label, scope):
        token = csrf_token(browsers["Ana"], "/account")
        browsers["Ana"].post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope,
                                                    "expiry": "never"})
        return KEY_SHAPE.findall(browsers["Ana"].get("/account").get_data(as_text=True))[-1]

    return app, session, tmp, browsers, csrf_token, make_key("writer", "read_write"), make_key("reader", "read_only")


def test_the_page_asks_once_with_the_box_unticked_and_a_member_is_not_offered_it(admin_house):
    app, session, tmp, browsers, token, writer, reader = admin_house
    arrival, item = placed_book(session, tmp)
    session.commit()
    media_id = item.media_id

    ana, sam = browsers["Ana"], browsers["Sam"]
    assert f"/media/{media_id}/delete" in text(ana.get(f"/media/{media_id}"))
    assert f"/media/{media_id}/delete" not in text(sam.get(f"/media/{media_id}"))
    page = ana.get(f"/media/{media_id}/delete").get_data(as_text=True)
    assert 'name="delete_files"' in page and 'name="delete_files" value="1" checked' not in page
    assert "Also delete its files from disk" in text(ana.get(f"/media/{media_id}/delete"))
    assert sam.get(f"/media/{media_id}/delete").status_code in (302, 303)


def test_posting_without_the_box_keeps_the_files_and_with_it_deletes_them(admin_house):
    app, session, tmp, browsers, token, writer, reader = admin_house
    arrival, item = placed_book(session, tmp)
    session.commit()
    ana = browsers["Ana"]
    media_id = item.media_id

    done = ana.post(f"/media/{media_id}/delete", data={"csrf_token": token(ana, f"/media/{media_id}/delete")})
    assert done.status_code == 303
    assert "Deleted “The Way of Kings”" in text(ana.get(done.headers["Location"]))
    assert library_file(tmp).exists()
    assert ana.get(f"/media/{media_id}").status_code == 404
    library_file(tmp).unlink()

    arrival2, item2 = placed_book(session, tmp)
    session.commit()
    with_files = ana.post(f"/media/{item2.media_id}/delete", data={
        "csrf_token": token(ana, f"/media/{item2.media_id}/delete"), "delete_files": "1"})
    assert "deleted from disk" in text(ana.get(with_files.headers["Location"]))
    assert not library_file(tmp).exists()


def test_the_api_deletes_with_an_admins_read_write_key_and_refuses_the_rest(admin_house):
    app, session, tmp, browsers, token, writer, reader = admin_house
    arrival, item = placed_book(session, tmp)
    session.commit()
    client = app.test_client()

    def call(key, path):
        return client.delete(path, headers={"Authorization": f"Bearer {key}"})

    assert call(reader, f"/api/v1/media/{item.media_id}").status_code == 403
    assert call("la_bad", f"/api/v1/media/{item.media_id}").status_code == 401
    assert call(writer, "/api/v1/media/999").get_json()["reason"] == "media_not_found"
    kept = call(writer, f"/api/v1/media/{item.media_id}").get_json()
    assert kept["deleted"][0]["id"] == item.media_id and kept["deleted"][0]["files_deleted"] == 0
    assert library_file(tmp).exists()
    library_file(tmp).unlink()

    arrival2, item2 = placed_book(session, tmp)
    session.commit()
    gone = call(writer, f"/api/v1/media/{item2.media_id}?delete_files=true").get_json()
    assert gone["deleted"][0]["files_deleted"] >= 1 and not library_file(tmp).exists()
