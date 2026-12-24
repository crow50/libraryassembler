"""Library roots with validation and working folders (#121, ADR 0007, spec 4.2 and section 6).

The ticket's tests: a root cannot be saved without passing the three checks; a saved root has its working folder and
.ignore. Around them: one root for each kind, the format list and layout template, and what a refusal leaves behind.
"""
from __future__ import annotations

import errno
import html
import os

import pytest
from libraryassembler.database import session_scope
from libraryassembler.library import MediaKind, roots
from libraryassembler.members import Acting, service as members
from libraryassembler.provenance import Entity, history
from libraryassembler.provenance.vocabulary import ActivityKind
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service
from sqlalchemy import select

BOOKS, AUDIO = MediaKind.BOOK, MediaKind.AUDIOBOOK


@pytest.fixture
def house(ready_app, add_member, sign_in):
    add_member(ready_app, "Ana", role="admin")
    add_member(ready_app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = ready_app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return ready_app, browsers


def save(app, changes: dict):
    with app.app_context(), session_scope(app) as session:
        return service.change(session, Acting.of(members.find(session, "Ana")), changes)


def stored(app, key: str):
    with app.app_context(), session_scope(app) as session:
        return service.get(session, key)


def refusal_of(app, changes: dict) -> Refusal:
    with pytest.raises(Refusal) as refused:
        save(app, changes)
    return refused.value


def names(folder) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


# --- the three checks --------------------------------------------------------------------------------------------


def test_a_folder_that_exists_is_writable_and_takes_a_hardlink_is_saved(house, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()

    assert save(app, {"books_root": str(root)}) == ["books_root"]

    assert stored(app, "books_root") == str(root)


@pytest.mark.parametrize("path, code", [("ebooks", "root_not_absolute"), ("./ebooks", "root_not_absolute")])
def test_a_root_must_be_a_full_path(house, path, code):
    app, browsers = house

    refused = refusal_of(app, {"books_root": path})

    assert refused.code == code and f"“{path}” is not a full path." in refused.detail
    assert stored(app, "books_root") is None


def test_a_folder_that_does_not_exist_is_refused_and_not_made(house, tmp_path):
    app, browsers = house
    missing = tmp_path / "not-there"

    refused = refusal_of(app, {"books_root": str(missing)})

    assert refused.code == "root_missing" and str(missing) in refused.detail
    assert not missing.exists() and stored(app, "books_root") is None


def test_a_file_is_not_a_root(house, tmp_path):
    app, browsers = house
    file = tmp_path / "a-file"
    file.write_text("x")

    assert refusal_of(app, {"books_root": str(file)}).code == "root_missing"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_a_folder_the_library_cannot_write_to_is_refused_with_what_the_system_said(house, tmp_path):
    app, browsers = house
    root = tmp_path / "read-only"
    root.mkdir()
    root.chmod(0o555)
    try:
        refused = refusal_of(app, {"books_root": str(root)})
    finally:
        root.chmod(0o755)

    assert refused.code == "root_not_writable" and "cannot write to" in refused.detail
    assert "Permission denied" in refused.detail
    assert stored(app, "books_root") is None and names(root) == []


@pytest.mark.parametrize("number", [errno.EPERM, errno.ENOTSUP, errno.EXDEV, errno.EMLINK])
def test_a_filesystem_that_refuses_a_hardlink_is_refused_and_the_reason_says_why_it_matters(house, tmp_path,
                                                                                            monkeypatch, number):
    app, browsers = house
    root = tmp_path / "no-links"
    root.mkdir()

    def refuse(source, target, **kwargs):
        raise OSError(number, os.strerror(number))

    monkeypatch.setattr(os, "link", refuse)
    refused = refusal_of(app, {"books_root": str(root)})

    assert refused.code == "root_no_hardlink"
    assert "does not accept a hardlink" in refused.detail and "torrents could not keep seeding" in refused.detail
    assert stored(app, "books_root") is None and names(root) == [], "the test file is removed"


def test_a_refused_root_leaves_no_working_folder_and_no_test_file_behind(house, tmp_path, monkeypatch):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()
    monkeypatch.setattr(os, "link", lambda *args, **kwargs: (_ for _ in ()).throw(OSError(errno.EPERM, "no")))

    refusal_of(app, {"books_root": str(root)})

    assert names(root) == []


def test_a_good_root_leaves_only_the_working_folder_no_test_files(house, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()

    save(app, {"books_root": str(root)})

    assert names(root) == [".libraryassembler"]


# --- the working folder -------------------------------------------------------------------------------------------


def test_a_saved_root_gets_its_hidden_working_folder_with_an_empty_ignore_and_the_four_subfolders(house, tmp_path):
    app, browsers = house
    root = tmp_path / "audiobooks"
    root.mkdir()

    save(app, {"audiobooks_root": str(root)})

    working = root / ".libraryassembler"
    assert working.is_dir() and roots.working_folder(root) == working
    assert names(working) == [".ignore", "leftovers", "recycle", "staging", "uploads"]
    assert (working / ".ignore").is_file() and (working / ".ignore").read_text() == ""
    assert all((working / name).is_dir() for name in roots.SUBFOLDERS)


def test_saving_a_root_again_keeps_what_is_in_its_working_folder(house, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()
    save(app, {"books_root": str(root)})
    (root / ".libraryassembler" / "staging" / "half-organized.epub").write_text("x")
    (root / ".libraryassembler" / ".ignore").write_text("keep me")

    roots.prepare_working_folder(str(root))

    assert (root / ".libraryassembler" / "staging" / "half-organized.epub").read_text() == "x"
    assert (root / ".libraryassembler" / ".ignore").read_text() == "keep me"


def test_the_working_folder_is_made_before_the_root_is_stored_so_a_failure_stores_nothing(house, tmp_path,
                                                                                          monkeypatch):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()

    def fail(path):
        raise Refusal("root_not_writable", {"path": path})

    # The registered setting holds its own reference to the function, so replace the setting for this test.
    from dataclasses import replace

    from libraryassembler.settings import REGISTRY

    monkeypatch.setitem(REGISTRY, "books_root", replace(REGISTRY["books_root"], prepare=fail))

    assert refusal_of(app, {"books_root": str(root)}).code == "root_not_writable"
    assert stored(app, "books_root") is None


# --- one root for each kind ---------------------------------------------------------------------------------------


def test_each_kind_has_its_own_root_and_neither_is_set_at_first(house, tmp_path):
    app, browsers = house
    books, audio = tmp_path / "ebooks", tmp_path / "audiobooks"
    books.mkdir()
    audio.mkdir()
    with app.app_context(), session_scope(app) as session:
        assert roots.status(session) == {BOOKS: None, AUDIO: None}

    save(app, {"books_root": str(books)})
    with app.app_context(), session_scope(app) as session:
        assert roots.status(session) == {BOOKS: books, AUDIO: None}
        assert roots.root_for(session, AUDIO) is None
    save(app, {"audiobooks_root": str(audio)})
    with app.app_context(), session_scope(app) as session:
        assert roots.root_for(session, AUDIO) == audio and roots.root_for(session, BOOKS) == books


@pytest.mark.parametrize("inner", ["same", "inside", "outside"])
def test_two_roots_may_not_be_the_same_folder_or_one_inside_the_other(house, tmp_path, inner):
    app, browsers = house
    books = tmp_path / "library"
    books.mkdir()
    (books / "sub").mkdir()
    save(app, {"books_root": str(books)})
    other = {"same": books, "inside": books / "sub", "outside": tmp_path}[inner]

    refused = refusal_of(app, {"audiobooks_root": str(other)})

    assert refused.code == "root_overlaps_other" and "Each kind needs a folder of its own" in refused.detail
    assert stored(app, "audiobooks_root") is None
    assert not (other / ".libraryassembler").exists() or other == books


def test_two_roots_next_to_each_other_are_fine_and_so_is_saving_both_at_once(house, tmp_path):
    app, browsers = house
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()

    assert sorted(save(app, {"books_root": str(one), "audiobooks_root": str(two)})) == [
        "audiobooks_root", "books_root"]


def test_two_overlapping_roots_in_one_form_save_neither(house, tmp_path):
    app, browsers = house
    top = tmp_path / "top"
    (top / "below").mkdir(parents=True)

    refused = refusal_of(app, {"books_root": str(top), "audiobooks_root": str(top / "below")})

    assert refused.code == "root_overlaps_other"
    assert stored(app, "books_root") is None and stored(app, "audiobooks_root") is None
    assert not (top / ".libraryassembler").exists()


def test_a_root_can_be_changed_to_another_valid_folder_and_cleared(house, tmp_path):
    app, browsers = house
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    save(app, {"books_root": str(first)})

    save(app, {"books_root": str(second)})
    assert stored(app, "books_root") == str(second) and (second / ".libraryassembler" / ".ignore").is_file()
    assert (first / ".libraryassembler").is_dir(), "the old working folder is left for the household to deal with"
    save(app, {"books_root": None})
    assert stored(app, "books_root") is None


def test_the_hook_where_later_slices_will_refuse_changing_a_root_in_use_exists(db_session):
    assert roots.in_use(db_session, BOOKS) is False


def test_a_root_change_is_recorded_with_the_old_and_the_new_path(house, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    save(app, {"books_root": str(root)})
    save(app, {"books_root": str(other)})

    with app.app_context(), session_scope(app) as session:
        items = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items
        attributes = [entity.attributes for entity in session.scalars(
            select(Entity).where(Entity.kind == "setting").order_by(Entity.id))]

    assert [(item.by, item.through) for item in items] == [("Ana", "web")] * 2
    assert attributes == [{"setting": "books_root", "old": None, "new": str(root)},
                          {"setting": "books_root", "old": str(root), "new": str(other)}]


# --- formats and layouts ------------------------------------------------------------------------------------------


def test_the_default_formats_are_those_of_spec_4_6_and_the_default_layout_that_of_4_9(db_session):
    assert roots.formats_for(db_session, BOOKS) == ["epub", "azw3", "mobi", "pdf"]
    assert roots.formats_for(db_session, AUDIO) == ["m4b", "mp3"]
    assert roots.layout_for(db_session, BOOKS) == roots.layout_for(db_session, AUDIO) == "{Author}/{Title}"


def test_the_format_list_keeps_its_order_and_cleans_its_lines(house):
    app, browsers = house

    save(app, {"books_formats": ["  mobi", "epub ", "", "pdf"]})

    assert stored(app, "books_formats") == ["mobi", "epub", "pdf"]


@pytest.mark.parametrize("formats, problem", [
    (["epub", "epub"], "names a format twice"),
    (["EPUB"], "'EPUB', which is not a file ending"),
    (["e pub"], "'e pub', which is not a file ending"),
    (["epub", ".mobi"], "'.mobi', which is not a file ending"),
    ([], "needs at least one entry"),
])
def test_a_format_list_that_will_not_do_is_refused(house, formats, problem):
    app, browsers = house

    refused = refusal_of(app, {"audiobooks_formats": formats})

    assert refused.code == "setting_invalid" and problem in refused.detail
    assert stored(app, "audiobooks_formats") == ["m4b", "mp3"]


@pytest.mark.parametrize("template", [
    "{Author}/{Title}", "{Author}/{Series}/{SeriesPosition} - {Title}", "{Author}/{Title} ({Year}) [{Format}]",
    "{Narrator}/{Title}", "{ASIN}", "Fixed/{Title}",
])
def test_a_layout_built_from_the_tokens_of_the_spec_is_accepted(house, template):
    app, browsers = house

    save(app, {"books_layout": template})

    assert stored(app, "books_layout") == template


@pytest.mark.parametrize("template, problem", [
    ("{Author}/{Titel}", "has {Titel}, which is not a token"),
    ("{Author}/{Title", "has a brace that is not part of a {Token}"),
    ("Author}/{Title}", "has a brace that is not part of a {Token}"),
    ("/{Author}/{Title}", "must be a folder under the root, not a full path"),
    ("~/{Title}", "must be a folder under the root, not a full path"),
    ("{Author}/../{Title}", "must not have an empty part, or . or .. in it"),
    ("{Author}//{Title}", "must not have an empty part"),
    ("{Author}/{Title}/", "must not have an empty part"),
    ("{Author}: {Title}", "has a character that some filesystems refuse"),
    ("{Author}/{Title}?", "has a character that some filesystems refuse"),
    ("{Author}\\{Title}", "has a character that some filesystems refuse"),
    ("x" * 201, "is longer than 200 characters"),
])
def test_a_layout_that_would_misfile_or_escape_the_root_is_refused(house, template, problem):
    app, browsers = house

    refused = refusal_of(app, {"audiobooks_layout": template})

    assert refused.code == "setting_invalid" and problem in refused.detail
    assert stored(app, "audiobooks_layout") == "{Author}/{Title}"


# --- the pages ---------------------------------------------------------------------------------------------------


def test_the_library_page_offers_a_root_a_format_list_and_a_layout_for_each_kind(house):
    app, browsers = house

    page = browsers["Ana"].get("/settings/library").get_data(as_text=True)

    for key in ("books_root", "audiobooks_root", "books_formats", "audiobooks_formats", "books_layout",
                "audiobooks_layout"):
        assert f'name="{key}"' in page, key
    assert "<textarea" in page and "epub\nazw3\nmobi\npdf" in page


def test_saving_a_root_on_the_page_works_and_a_refusal_shows_after_the_redirect(house, csrf_token, tmp_path):
    app, browsers = house
    good, missing = tmp_path / "good", tmp_path / "missing"
    good.mkdir()

    browsers["Ana"].post("/settings/library", data={"csrf_token": csrf_token(browsers["Ana"], "/settings/library"),
                                                    "books_root": str(missing)})
    refusal = html.unescape(browsers["Ana"].get("/settings/library").get_data(as_text=True))
    browsers["Ana"].post("/settings/library", data={"csrf_token": csrf_token(browsers["Ana"], "/settings/library"),
                                                    "books_root": str(good)})
    saved = html.unescape(browsers["Ana"].get("/settings/library").get_data(as_text=True))

    assert f"The folder “{missing}” does not exist" in refusal and 'role="alert"' in refusal
    assert "Saved." in saved and f'value="{good}"' in saved
    assert (good / ".libraryassembler" / ".ignore").is_file()


def test_a_plain_member_cannot_save_a_root(house, csrf_token, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()

    response = browsers["Sam"].post("/settings/library", data={
        "csrf_token": csrf_token(browsers["Sam"], "/account"), "books_root": str(root)})

    assert response.status_code == 403 and names(root) == [] and stored(app, "books_root") is None
