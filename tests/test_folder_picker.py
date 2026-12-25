"""Choosing a library root by browsing the server's folders, and making one that is not there (#168)."""
from __future__ import annotations

import html
import os

import pytest
from libraryassembler.library import folders
from libraryassembler.refusal import Refusal


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


class _Refused:
    def __init__(self, code):
        self.code = code

    def __enter__(self):
        return self

    def __exit__(self, kind, error, tb):
        assert isinstance(error, Refusal) and error.code == self.code, repr(error)
        return True


# --- the service -----------------------------------------------------------------------------------------------------


def test_a_listing_shows_folder_names_only_sorted_without_hidden_ones_and_a_way_up(tmp_path):
    for name in ("beta", "Alpha", ".hidden", "gamma"):
        (tmp_path / name).mkdir()
    (tmp_path / "a file.txt").write_text("not listed")

    view = folders.listing(str(tmp_path))

    assert view.folders == ["Alpha", "beta", "gamma"] and view.parent == tmp_path.parent and view.writable
    assert folders.listing("/").parent is None


@pytest.mark.parametrize("bad", ["relative/path", "/no/such/folder/anywhere"])
def test_a_path_that_is_not_a_readable_folder_is_refused(bad):
    with _Refused("folder_not_found"):
        folders.listing(bad)


def test_a_file_is_not_a_folder(tmp_path):
    (tmp_path / "f").write_text("x")

    with _Refused("folder_not_found"):
        folders.listing(str(tmp_path / "f"))


def test_a_long_list_is_cut_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(folders, "LIMIT", 3)
    for n in range(5):
        (tmp_path / f"d{n}").mkdir()

    view = folders.listing(str(tmp_path))

    assert view.folders == ["d0", "d1", "d2"] and view.more


def test_a_folder_is_made_inside_the_one_given_and_one_that_is_there_is_not_an_error(tmp_path):
    made = folders.create(str(tmp_path), "  New   Library ")

    assert made == tmp_path / "New Library" and made.is_dir()
    assert folders.create(str(tmp_path), "New Library") == made


@pytest.mark.parametrize("name", ["", "   ", "a/b", "..", ".", ".hidden", "a\\b", "x" * 201, "a\x00b"])
def test_a_name_that_is_not_one_plain_name_is_refused_and_nothing_is_made(tmp_path, name):
    with _Refused("folder_name_invalid"):
        folders.create(str(tmp_path), name)

    assert os.listdir(tmp_path) == []


def test_a_folder_that_cannot_be_made_says_what_the_system_said(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        if os.access(locked, os.W_OK):
            pytest.skip("running as a user that ignores permissions")
        with _Refused("folder_not_creatable"):
            folders.create(str(locked), "inside")
    finally:
        locked.chmod(0o700)


# --- the pages -------------------------------------------------------------------------------------------------------


@pytest.fixture
def house(ready_app, add_member, sign_in):
    add_member(ready_app, "Ana", role="admin")
    add_member(ready_app, "Sam", role="member")
    clients = {}
    for name in ("Ana", "Sam"):
        clients[name] = ready_app.test_client()
        assert sign_in(clients[name], name).status_code == 303
    return ready_app, clients


def test_the_library_settings_page_links_to_the_picker(house):
    app, clients = house

    page = text(clients["Ana"].get("/settings/library"))

    assert "/settings/library/folders?kind=book" in page and "/settings/library/folders?kind=audiobook" in page


def test_an_admin_browses_into_a_folder_makes_one_and_chooses_it_as_the_root(house, tmp_path, csrf_token):
    app, clients = house
    ana = clients["Ana"]
    (tmp_path / "media").mkdir()

    page = text(ana.get(f"/settings/library/folders?kind=book&path={tmp_path}"))
    assert f"You are in <code>{tmp_path}</code>" in page and ">media</a>" in page and "up to" in page

    token = csrf_token(ana, "/settings/library")
    made = ana.post("/settings/library/folders/create",
                    data={"csrf_token": token, "kind": "book", "path": str(tmp_path), "name": "Books"})
    assert "Made “Books”." in text(ana.get(made.headers["Location"]))
    assert (tmp_path / "Books").is_dir()

    chosen = ana.post("/settings/library/folders/use", data={"csrf_token": token, "kind": "book",
                                                             "path": str(tmp_path / "Books")})
    assert f"The ebook root is now {tmp_path / 'Books'}." in text(ana.get(chosen.headers["Location"]))
    assert (tmp_path / "Books" / ".libraryassembler" / ".ignore").exists()  # saved with the usual checks
    assert str(tmp_path / "Books") in text(ana.get("/settings/library"))


def test_choosing_a_folder_gets_the_same_checks_as_typing_it(house, tmp_path, csrf_token):
    app, clients = house
    ana = clients["Ana"]
    token = csrf_token(ana, "/settings/library")
    (tmp_path / "books").mkdir()
    ana.post("/settings/library/folders/use",
             data={"csrf_token": token, "kind": "book", "path": str(tmp_path / "books")})

    inside = ana.post("/settings/library/folders/use", data={"csrf_token": token, "kind": "audiobook",
                                                             "path": str(tmp_path / "books")})

    assert "same folder, or one is inside the other" in text(ana.get(inside.headers["Location"]))


def test_a_bad_path_or_name_is_said_in_words(house, tmp_path, csrf_token):
    app, clients = house
    ana = clients["Ana"]

    missing = ana.get("/settings/library/folders?kind=book&path=/no/such/place")
    token = csrf_token(ana, "/settings/library")
    named = ana.post("/settings/library/folders/create",
                     data={"csrf_token": token, "kind": "book", "path": str(tmp_path), "name": "a/b"})

    assert missing.status_code == 404 and "does not exist, is not a folder" in text(missing)
    assert "must be one plain name" in text(ana.get(named.headers["Location"]))


def test_the_picker_starts_at_the_current_root_and_a_plain_member_is_refused(house, tmp_path, csrf_token):
    app, clients = house
    (tmp_path / "root").mkdir()
    ana = clients["Ana"]
    token = csrf_token(ana, "/settings/library")
    ana.post("/settings/library/folders/use",
             data={"csrf_token": token, "kind": "book", "path": str(tmp_path / "root")})

    start = text(ana.get("/settings/library/folders?kind=book"))
    refused = clients["Sam"].get("/settings/library/folders")
    forbidden = clients["Sam"].post("/settings/library/folders/create",
                                    data={"csrf_token": csrf_token(clients["Sam"], "/account"), "path": str(tmp_path),
                                          "name": "x"})

    assert f"You are in <code>{tmp_path / 'root'}</code>" in start
    assert refused.status_code == 403 and forbidden.status_code == 403 and not (tmp_path / "x").exists()
    assert app.test_client().get("/settings/library/folders").status_code == 303
    assert "?kind=audiobook&path=" in start
