"""Arrivals, items, hashing, splitting and browser upload (#144, #148, spec 4.8, ADR 0007).

The ticket's tests: an upload of an epub, an m4b, a three-part mp3 audiobook and a folder of two books each makes the
arrivals and items the spec says, with hashes; a kind with no root refuses the upload with the reason; an exact
duplicate of a held copy is reported against it and left where it is.
"""
from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import service, split
from libraryassembler.ingestion.models import Arrival, FileRole, ItemState
from libraryassembler.library import media as media_service
from libraryassembler.library.kinds import MediaKind
from libraryassembler.library.models import Copy, Part
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Activity, Entity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, EntityKind, Through
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")
SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
BOOK, AUDIO = MediaKind.BOOK, MediaKind.AUDIOBOOK


class _Refused:
    def __init__(self, code: str) -> None:
        self.code = code
        self.refusal: Refusal | None = None

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        assert isinstance(error, Refusal), f"expected a refusal, got {error!r}"
        assert error.code == self.code, error.code
        self.refusal = error
        return True


def refused(code: str) -> _Refused:
    return _Refused(code)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def named(items: dict[str, bytes]) -> list[tuple[str, io.BytesIO]]:
    """Files to upload by name; a "/" in a name is a folder."""
    return [(name, io.BytesIO(data)) for name, data in items.items()]


@pytest.fixture
def library(make_ready_app, tmp_path):
    """A migrated app with a books root and an audiobooks root, and a session. No application context is left open."""
    app = make_ready_app("ingest")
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


def tree(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


# --- splitting, without a disk ---------------------------------------------------------------------------------------


def groups(kind, *paths, formats=None):
    formats = formats or (["epub", "azw3", "mobi", "pdf"] if kind is BOOK else ["m4b", "mp3"])
    return split.split(kind, list(paths), formats)


def test_each_ebook_file_is_one_copy():
    found = groups(BOOK, "Dune.epub", "Emma.pdf", "notes.txt")

    assert [(group.label, group.format) for group in found] == [("Dune", "epub"), ("Emma", "pdf")]
    # Two copies in the folder, so the note rides on neither.
    assert all(group.files == [(f"{group.label}.{group.format}", FileRole.PART)] for group in found)


def test_an_m4b_is_one_copy_and_loose_mp3_parts_of_a_folder_are_one_copy_in_natural_order():
    single = groups(AUDIO, "Dune.m4b")
    parts = groups(AUDIO, "Dune/Part 10.mp3", "Dune/Part 2.mp3", "Dune/Part 1.mp3")

    assert [(group.label, group.format) for group in single] == [("Dune", "m4b")]
    assert [(group.label, group.format, [path for path, _ in group.files]) for group in parts] == [
        ("Dune", "mp3", ["Dune/Part 1.mp3", "Dune/Part 2.mp3", "Dune/Part 10.mp3"])]


def test_a_folder_holding_several_books_splits_by_subfolder():
    found = groups(AUDIO, "Series/Book One/1.mp3", "Series/Book One/2.mp3", "Series/Book Two/1.mp3")

    assert [(group.label, len(group.files)) for group in found] == [("Book One", 2), ("Book Two", 1)]


def test_a_folder_that_mixes_a_whole_book_with_loose_parts_is_ambiguous_not_guessed():
    [group] = groups(AUDIO, "Mixed/Whole.m4b", "Mixed/1.mp3", "Mixed/2.mp3")

    assert group.ambiguous and len(group.files) == 3 and group.label == "Mixed"


def test_extras_ride_along_with_the_one_copy_of_their_folder_and_evidence_is_marked():
    [group] = groups(AUDIO, "Dune/1.mp3", "Dune/cover.jpg", "Dune/Dune.cue", "Dune/metadata.opf", "Dune/readme.txt",
                     "Dune/virus.exe")

    assert [(path, role.value) for path, role in group.files] == [
        ("Dune/1.mp3", "part"), ("Dune/cover.jpg", "extra"), ("Dune/Dune.cue", "extra"),
        ("Dune/metadata.opf", "evidence"), ("Dune/readme.txt", "extra")]


def test_extras_are_not_given_to_one_of_several_copies_in_a_folder():
    found = groups(BOOK, "Shelf/a.epub", "Shelf/b.epub", "Shelf/cover.jpg")

    assert [[path for path, _ in group.files] for group in found] == [["Shelf/a.epub"], ["Shelf/b.epub"]]


# --- receiving an upload ---------------------------------------------------------------------------------------------


def test_an_epub_is_kept_hashed_and_becomes_one_queued_item(library):
    app, session, tmp = library
    data = b"PK\x03\x04 an epub"

    arrival = service.receive_upload(session, SAM, "book", named({"Dune.epub": data}))

    [item] = arrival.items
    assert (arrival.kind, arrival.source) == ("book", "upload")
    assert (item.state, item.label, item.format, item.kind) == ("queued", "Dune", "epub", "book")
    [file] = item.files
    assert (file.path, file.role, file.size, file.content_hash) == ("Dune.epub", "part", len(data), sha(data))
    origin = tmp / "books" / ".libraryassembler" / "uploads" / str(arrival.id)
    assert arrival.origin == str(origin) and (origin / "Dune.epub").read_bytes() == data
    assert not service.is_complete(arrival) or item.state in ("organized", "in_review", "failed")


def test_an_m4b_and_a_three_part_mp3_audiobook_and_a_folder_of_two_books_each_make_their_items(library):
    app, session, tmp = library

    single = service.receive_upload(session, SAM, "audiobook", named({"Dune.m4b": b"m4b"}))
    parts = service.receive_upload(session, SAM, "audiobook", named({
        "Emma/Part 1.mp3": b"1", "Emma/Part 2.mp3": b"2", "Emma/Part 3.mp3": b"3", "Emma/cover.jpg": b"jpg"}))
    shelf = service.receive_upload(session, SAM, "book", named({"Shelf/a.epub": b"a", "Shelf/b.epub": b"b"}))

    assert [(item.label, item.format, len(item.files)) for item in single.items] == [("Dune", "m4b", 1)]
    [emma] = parts.items
    assert (emma.label, emma.format) == ("Emma", "mp3")
    assert [(f.position, f.path, f.role) for f in emma.files] == [
        (1, "Emma/Part 1.mp3", "part"), (2, "Emma/Part 2.mp3", "part"), (3, "Emma/Part 3.mp3", "part"),
        (4, "Emma/cover.jpg", "extra")]
    assert [(item.label, len(item.files)) for item in shelf.items] == [("a", 1), ("b", 1)]
    assert tree(tmp / "audio" / ".libraryassembler" / "uploads" / str(parts.id)) == [
        "Emma/Part 1.mp3", "Emma/Part 2.mp3", "Emma/Part 3.mp3", "Emma/cover.jpg"]
    assert sorted(path.name for path in (tmp / "books" / ".libraryassembler" / "uploads").iterdir()) == [
        str(shelf.id)]  # each kind keeps its uploads in its own root


def test_the_hash_is_the_sha256_of_exactly_the_bytes_received_even_for_a_large_file(library):
    app, session, tmp = library
    data = bytes(range(256)) * (service.CHUNK // 256 * 2 + 3)  # more than two chunks

    arrival = service.receive_upload(session, SAM, "book", named({"Big.epub": data}))

    assert arrival.items[0].files[0].content_hash == sha(data) and arrival.items[0].files[0].size == len(data)


def test_a_kind_with_no_root_refuses_the_upload_with_the_reason_and_keeps_nothing(make_ready_app, tmp_path):
    app = make_ready_app("noroot")
    session = get_session_factory(app)()

    with refused("kind_not_set_up") as why:
        service.receive_upload(session, SAM, "book", named({"Dune.epub": b"x"}))

    assert "Books are not set up" in why.refusal.detail
    assert session.scalar(select(func.count(Arrival.id))) == 0 and why.refusal.status == 409


@pytest.mark.parametrize("files, code", [
    ({}, "upload_nothing"),
    ({"cover.jpg": b"x"}, "upload_no_parts"),
    ({"virus.exe": b"x", "Dune.epub": b"x"}, "upload_format_not_listed"),
    ({"Dune": b"x"}, "upload_format_not_listed"),
    ({"../Dune.epub": b"x"}, "upload_name_invalid"),
    ({"/etc/Dune.epub": b"x"}, "upload_name_invalid"),
    ({".hidden.epub": b"x"}, "upload_name_invalid"),
    ({"a//b.epub": b"x"}, "upload_name_invalid"),
    ({"x\x00.epub": b"x"}, "upload_name_invalid"),
    ({"dir./a.epub": b"x"}, "upload_name_invalid"),
    ({"a" * 201 + ".epub": b"x"}, "upload_name_invalid"),
])
def test_an_upload_that_cannot_be_taken_is_refused_before_anything_is_kept(library, files, code):
    app, session, tmp = library
    activities = session.scalar(select(func.count(Activity.id)))

    with refused(code):
        service.receive_upload(session, SAM, "book", named(files))

    assert session.scalar(select(func.count(Arrival.id))) == 0
    assert session.scalar(select(func.count(Activity.id))) == activities
    assert list((tmp / "books" / ".libraryassembler" / "uploads").iterdir()) == []


def test_the_same_name_twice_even_in_another_case_is_refused(library):
    app, session, _ = library

    with refused("upload_name_invalid") as why:
        service.receive_upload(session, SAM, "book", [("Dune.epub", io.BytesIO(b"1")), ("DUNE.EPUB", io.BytesIO(b"2"))])

    assert "twice" in why.refusal.detail


def test_a_backslash_path_from_a_windows_browser_is_a_folder(library):
    app, session, _ = library

    arrival = service.receive_upload(session, SAM, "audiobook", named({"Emma\\1.mp3": b"1", "Emma\\2.mp3": b"2"}))

    assert [(item.label, [f.path for f in item.files]) for item in arrival.items] == [
        ("Emma", ["Emma/1.mp3", "Emma/2.mp3"])]


def test_too_many_files_and_a_file_that_is_too_big_are_refused_and_what_was_written_is_removed(library, monkeypatch):
    app, session, tmp = library
    settings.change(session, ADMIN, {"upload_max_files": 2})

    with refused("upload_too_many_files") as why:
        service.receive_upload(session, SAM, "book", named({"a.epub": b"1", "b.epub": b"2", "c.epub": b"3"}))
    assert why.refusal.details == {"count": 3, "maximum": 2} and why.refusal.status == 413

    real = service.settings.get
    monkeypatch.setattr(service.settings, "get",
                        lambda session, key: 0.000001 if key == "upload_max_file_gb" else real(session, key))
    with refused("upload_file_too_big") as big:
        service.receive_upload(session, SAM, "book", named({"ok.epub": b"x" * 10, "big.epub": b"x" * 5000}))

    assert "big.epub" in big.refusal.detail and big.refusal.status == 413
    assert list((tmp / "books" / ".libraryassembler" / "uploads").iterdir()) == []
    assert session.scalar(select(func.count(Arrival.id))) == 0


def test_an_upload_is_an_arrival_activity_with_one_part_entity_per_file_by_hash(library):
    app, session, _ = library
    first = b"first book"

    arrival = service.receive_upload(session, SAM, "book", named({"a.epub": first, "b.epub": b"second"}))

    activity = session.get(Activity, arrival.activity_id)
    assert (activity.kind, activity.outcome, activity.through) == (ActivityKind.ARRIVAL.value, "succeeded", "web")
    parts = session.scalars(select(Entity).where(Entity.generated_by_id == activity.id,
                                                 Entity.kind == EntityKind.PART.value)).all()
    assert {entity.subject_id for entity in parts} == {sha(first), sha(b"second")}
    assert history.activity_log(session, kind=ActivityKind.ARRIVAL).items[0].by == "Sam"


# --- duplicates and ambiguity wait for a person ----------------------------------------------------------------------


def hold(session, title, *parts: bytes) -> Copy:
    """A held copy with these parts, as the placement ticket will make them."""
    media = media_service.create_media(session, SAM, kind="book", title=title)
    copy = Copy(media_id=media.id, format="epub", state="organized", added_at=media.created_at)
    session.add(copy)
    session.flush()
    for position, data in enumerate(parts, start=1):
        session.add(Part(copy_id=copy.id, position=position, path=f"p{position}", size=len(data),
                         content_hash=sha(data)))
    session.flush()
    return copy


def test_an_exact_duplicate_of_a_held_copy_is_reported_against_it_and_left_where_it_is(library):
    app, session, tmp = library
    held = hold(session, "Dune", b"the bytes")

    arrival = service.receive_upload(session, SAM, "book", named({"again.epub": b"the bytes", "new.epub": b"fresh"}))

    duplicate, fresh = arrival.items
    assert (duplicate.state, duplicate.reason_code) == (ItemState.IN_REVIEW.value, "review_exact_duplicate")
    assert duplicate.reason_details == {"title": "Dune", "copy_id": held.id}
    assert "copy %d of “Dune”" % held.id in service.reason_sentence(duplicate)
    assert fresh.state == "queued" and fresh.reason_code is None
    assert (Path(arrival.origin) / "again.epub").exists()


def test_a_copy_with_only_some_of_its_parts_held_is_not_an_exact_duplicate(library):
    app, session, _ = library
    hold(session, "Emma", b"1", b"2", b"3")

    arrival = service.receive_upload(session, SAM, "audiobook", named({"Emma/1.mp3": b"1", "Emma/2.mp3": b"2"}))

    assert arrival.items[0].state == "queued"


def test_an_ambiguous_folder_goes_to_review_with_its_reason_and_the_arrival_is_complete_once_nothing_is_queued(library):
    app, session, _ = library

    arrival = service.receive_upload(session, SAM, "audiobook", named({
        "Mixed/Whole.m4b": b"w", "Mixed/1.mp3": b"1", "Mixed/2.mp3": b"2"}))

    [item] = arrival.items
    assert (item.state, item.reason_code) == ("in_review", "review_ambiguous_split")
    assert "mixes a whole-book file with loose parts" in service.reason_sentence(item)
    assert service.is_complete(arrival) is True
    assert [waiting.id for waiting in service.waiting(session)] == [item.id]


def test_an_arrival_with_a_queued_item_is_not_complete(library):
    app, session, _ = library

    arrival = service.receive_upload(session, SAM, "book", named({"a.epub": b"a"}))

    assert service.is_complete(arrival) is False and service.waiting(session) == []


def test_arrivals_are_listed_newest_first_a_page_at_a_time_and_a_missing_one_is_refused(library):
    from libraryassembler.api.schemas import PageParams

    app, session, _ = library
    ids = [service.receive_upload(session, SAM, "book", named({f"{n}.epub": str(n).encode()})).id for n in range(3)]

    first, cursor = service.recent(session, PageParams(limit=2))
    rest, end = service.recent(session, PageParams(limit=2, cursor=cursor))

    assert [arrival.id for arrival in first + rest] == ids[::-1] and end is None
    with refused("arrival_not_found") as why:
        service.get(session, 99)
    assert why.refusal.status == 404


# --- the pages and the API -------------------------------------------------------------------------------------------


@pytest.fixture
def house(library, add_member, sign_in, csrf_token):
    app, _, tmp = library
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    assert sign_in(browser, "Sam").status_code == 303

    def make_key(label, scope):
        token = csrf_token(browser, "/account")
        browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    return app, browser, make_key("reader", "read_only"), tmp


def page(response) -> str:
    import html

    return html.unescape(response.get_data(as_text=True))


def post_upload(browser, csrf_token, kind, files):
    return browser.post("/upload", data={"csrf_token": csrf_token(browser, "/upload"), "kind": kind,
                                         "files": [(io.BytesIO(data), name) for name, data in files.items()]},
                        content_type="multipart/form-data")


def test_the_upload_page_asks_for_the_kind_first_and_says_which_have_no_root(make_ready_app, add_member, sign_in):
    app = make_ready_app("rootless")
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    sign_in(browser, "Sam")

    text = page(browser.get("/upload?kind=audiobook"))

    assert 'value="audiobook" checked' in text and text.count("no root folder yet") == 2
    assert 'enctype="multipart/form-data"' in text and 'name="csrf_token"' in text and text.count("<script") == 1


def test_a_member_uploads_files_and_sees_them_on_the_activity_page(house, csrf_token):
    app, browser, _, tmp = house

    done = post_upload(browser, csrf_token, "book", {"Dune.epub": b"dune", "Emma.epub": b"emma"})

    assert done.status_code == 303 and done.headers["Location"].split("#")[0].endswith("/activity")
    shown = page(browser.get(done.headers["Location"]))
    assert "Received 2 files as 2 items. 2 need a look." in shown  # these are not real epubs: nothing to go on
    assert "Arrival 1" in shown and "Dune" in shown and "Emma" in shown and "in review" in shown
    assert (tmp / "books" / ".libraryassembler" / "uploads" / "1" / "Dune.epub").read_bytes() == b"dune"


def test_a_refused_upload_draws_the_page_again_with_the_reason_and_its_status(house, csrf_token):
    app, browser, _, _ = house

    no_formats = post_upload(browser, csrf_token, "book", {"virus.exe": b"x"})
    no_kind = post_upload(browser, csrf_token, "", {"Dune.epub": b"x"})
    nothing = browser.post("/upload", data={"csrf_token": csrf_token(browser, "/upload"), "kind": "book"})

    assert no_formats.status_code == 400 and "which books do not take" in page(no_formats)
    assert no_kind.status_code == 400 and "not a kind of media" in page(no_kind)
    assert nothing.status_code == 400 and "No files were chosen" in page(nothing)
    assert "Nothing has arrived yet" in page(browser.get("/activity"))


def test_an_upload_to_an_unset_kind_is_a_409_page_with_the_reason(make_ready_app, add_member, sign_in, csrf_token):
    app = make_ready_app("rootless2")
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    sign_in(browser, "Sam")

    response = post_upload(browser, csrf_token, "book", {"Dune.epub": b"x"})

    assert response.status_code == 409 and "Books are not set up" in page(response)


def test_the_activity_page_puts_what_needs_a_look_first_and_says_why(house, csrf_token):
    app, browser, _, _ = house
    post_upload(browser, csrf_token, "audiobook", {"Mixed/Whole.m4b": b"w", "Mixed/1.mp3": b"1"})

    text = page(browser.get("/activity"))

    assert text.index("Needs a look (1)") < text.index("Arrivals")
    assert "in review" in text and "mixes a whole-book file with loose parts" in text
    assert "review screen is not built yet" in text


def test_the_activity_page_and_upload_need_a_signed_in_member(house):
    app, *_ = house

    for path in ("/activity", "/upload"):
        assert app.test_client().get(path).status_code == 303


def test_the_arrivals_api_lists_and_reads_with_items_files_hashes_and_reasons(house, csrf_token):
    app, browser, key, _ = house
    post_upload(browser, csrf_token, "audiobook", {"Mixed/Whole.m4b": b"w", "Mixed/1.mp3": b"1"})
    post_upload(browser, csrf_token, "book", {"Dune.epub": b"dune"})
    headers = {"Authorization": f"Bearer {key}"}

    listing = app.test_client().get("/api/v1/arrivals?limit=1", headers=headers).get_json()
    one = app.test_client().get("/api/v1/arrivals/1", headers=headers).get_json()
    missing = app.test_client().get("/api/v1/arrivals/99", headers=headers)

    assert [arrival["id"] for arrival in listing["items"]] == [2] and listing["next_cursor"]
    assert listing["items"][0]["items"][0]["files"][0]["sha256"] == sha(b"dune")
    [item] = one["items"]
    assert (one["complete"], item["state"], item["reason_code"]) == (True, "in_review", "review_ambiguous_split")
    assert "mixes a whole-book file" in item["reason"] and [f["role"] for f in item["files"]] == ["part", "part"]
    assert missing.status_code == 404 and missing.get_json()["reason"] == "arrival_not_found"
    assert app.test_client().get("/api/v1/arrivals").status_code == 401
    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]
    assert {"/api/v1/arrivals", "/api/v1/arrivals/{arrival_id}"} <= set(paths)


# --- upload through the API (#187) ------------------------------------------------------------------------------------


def test_an_upload_through_the_api_is_identified_and_filed_and_needs_a_read_write_key(house, csrf_token):
    from test_identification import epub

    app, browser, read_only, tmp = house
    token = csrf_token(browser, "/account")
    browser.post("/account/keys", data={"csrf_token": token, "label": "writer", "scope": "read_write",
                                        "expiry": "never"})
    writer = KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    def upload(key, kind="book", files=None):
        data = {"kind": kind, "files": [(io.BytesIO(body), name) for name, body in (files or {
            "kings.epub": epub("The Way of Kings", ("Brandon Sanderson",))}).items()]}
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return app.test_client().post("/api/v1/arrivals", data=data, headers=headers,
                                      content_type="multipart/form-data")

    done = upload(writer)

    assert done.status_code == 201, done.get_data(as_text=True)
    [item] = done.get_json()["items"]
    assert (item["state"], item["format"], item["kind"]) == ("organized", "epub", "book") and item["copy_id"]
    assert (tmp / "books" / "Brandon Sanderson" / "The Way of Kings").is_dir()
    assert app.test_client().get(f"/api/v1/arrivals/{done.get_json()['id']}",
                                 headers={"Authorization": f"Bearer {writer}"}).get_json()["complete"] is True
    assert upload(read_only).status_code == 403 and upload(None).status_code == 401


def test_an_upload_through_the_api_that_cannot_be_taken_says_why(house, csrf_token):
    app, browser, read_only, tmp = house
    token = csrf_token(browser, "/account")
    browser.post("/account/keys", data={"csrf_token": token, "label": "writer", "scope": "read_write",
                                        "expiry": "never"})
    writer = KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]
    headers = {"Authorization": f"Bearer {writer}"}

    nothing = app.test_client().post("/api/v1/arrivals", data={"kind": "book"}, headers=headers,
                                     content_type="multipart/form-data")
    odd = app.test_client().post("/api/v1/arrivals", headers=headers, content_type="multipart/form-data",
                                 data={"kind": "book", "files": [(io.BytesIO(b"x"), "notes.docx")]})
    wrong = app.test_client().post("/api/v1/arrivals", headers=headers, content_type="multipart/form-data",
                                   data={"kind": "comic", "files": [(io.BytesIO(b"x"), "a.epub")]})

    assert nothing.status_code == 400 and nothing.get_json()["reason"] == "upload_nothing"
    assert odd.get_json()["reason"] == "upload_format_not_listed"
    assert wrong.status_code in (400, 422) and wrong.get_json()["reason"]
    assert "post" in app.test_client().get("/api/v1/openapi.json").get_json()["paths"]["/api/v1/arrivals"]
