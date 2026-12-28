"""Media, identifiers, copies and parts, with the media API (#134, spec 3 and 4.5).

The ticket's tests: a media made through the service and through the API, the spine says who made it, and an
identifier cannot be attached to two media silently. Around them: each identifier scheme's normal form, what a
refusal leaves behind (nothing), paging, and what a read-only key may do.
"""
from __future__ import annotations

import re

import pytest
from libraryassembler.api.schemas import PageParams
from libraryassembler.library import identifiers, media as media_service
from libraryassembler.library.models import Copy, Identifier, Media, Part
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Activity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.refusal import Refusal
from sqlalchemy import func, select

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
SAM_KEY = Acting(Actor.member_through_key(2, "Sam", "AbCd1234", "agent-laptop"), Role.MEMBER, Through.API, 2)


def refused(code: str):
    return _Refused(code)


class _Refused:
    """``with refused("identifier_held") as why`` passes only if the block raises that refusal."""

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


# --- the names a media is known by ---------------------------------------------------------------------------------


@pytest.mark.parametrize("typed", ["0-306-40615-2", "0306406152", "978-0-306-40615-7", "9780306406157", " 0306406152 "])
def test_an_isbn_is_kept_as_one_isbn13_however_it_was_typed(typed):
    assert identifiers.normalise("isbn", typed) == ("isbn", "9780306406157")


def test_an_isbn_10_ending_in_x_converts_too():
    assert identifiers.normalise("ISBN", "080442957X") == ("isbn", "9780804429573")


@pytest.mark.parametrize("typed", ["0306406153", "9780306406158", "12345", "", "97803064061", "9770306406157"])
def test_an_isbn_with_a_wrong_check_digit_or_length_is_refused(typed):
    with refused("identifier_invalid") as why:
        identifiers.normalise("isbn", typed)

    assert "ISBN" in why.refusal.detail


def test_an_asin_is_ten_upper_case_letters_and_digits():
    assert identifiers.normalise("asin", " b00zv9pxp2 ") == ("asin", "B00ZV9PXP2")
    for bad in ("B00ZV9PXP", "B00ZV9PXP2X", "B00ZV9-XP2"):
        with refused("identifier_invalid"):
            identifiers.normalise("asin", bad)


def test_provider_ids_have_one_normal_form_each():
    assert identifiers.normalise("openlibrary", "ol45883w") == ("openlibrary", "OL45883W")
    assert identifiers.normalise("hardcover", " 12345 ") == ("hardcover", "12345")
    with refused("identifier_invalid"):
        identifiers.normalise("openlibrary", "45883")
    with refused("identifier_invalid"):
        identifiers.normalise("hardcover", "has space")


def test_a_scheme_outside_the_closed_set_is_refused_and_the_refusal_lists_the_set():
    with refused("identifier_invalid") as why:
        identifiers.normalise("goodreads", "1")

    assert "isbn" in why.refusal.detail and "hardcover" in why.refusal.detail


# --- making a media -------------------------------------------------------------------------------------------------


def test_a_media_is_made_with_a_kind_a_title_and_authors(db_session):
    media = media_service.create_media(db_session, SAM, kind="Book", title="  The   Hobbit ",
                                       authors="J. R. R. Tolkien; ; J. R. R. Tolkien\nChristopher Tolkien")

    assert (media.kind, media.title) == ("book", "The Hobbit")
    assert media.author_names == ["J. R. R. Tolkien", "Christopher Tolkien"]
    assert media.wanted is False and media.unverified is True and media.copies == []


def test_authors_may_be_given_as_a_list(db_session):
    media = media_service.create_media(db_session, SAM, kind="audiobook", title="Dune",
                                       authors=["Frank Herbert", "frank herbert", "Scott Brick; Simon Vance"])

    assert media.author_names == ["Frank Herbert", "Scott Brick", "Simon Vance"]


def test_a_media_may_be_made_wanted_with_no_authors_and_no_copy(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="Unknown", wanted=True)

    assert media.wanted and media.author_names == [] and media.copies == []


@pytest.mark.parametrize("title, problem", [("", "empty"), ("   \n ", "empty"), ("x" * 501, "longer than 500")])
def test_a_title_that_will_not_do_is_refused_with_the_reason(db_session, title, problem):
    with refused("media_title_invalid") as why:
        media_service.create_media(db_session, SAM, kind="book", title=title)

    assert problem in why.refusal.detail


def test_a_kind_outside_the_closed_set_is_refused(db_session):
    with refused("media_kind_invalid"):
        media_service.create_media(db_session, SAM, kind="comic", title="X")


def test_making_a_media_records_who_made_it_and_the_first_value_of_each_field(db_session):
    media = media_service.create_media(db_session, SAM_KEY, kind="book", title="The Hobbit", authors="Tolkien",
                                       description="There and back again.",
                                       identifier_pairs=[("isbn", "0-306-40615-2")])

    [item] = history.media_history(db_session, media.id).items
    assert item.kind == ActivityKind.MEDIA_ADDED.value and item.outcome == "succeeded"
    assert item.by == "Sam, through key agent-laptop"
    assert item.through == "api"
    title = history.field_origin(db_session, media.id, "title")
    assert (title.current.value, title.current.origin, title.current.source.name) == ("The Hobbit", "person", "Sam")
    assert history.field_origin(db_session, media.id, "authors").current.value == ["Tolkien"]
    assert history.field_origin(db_session, media.id, "description").current.value == "There and back again."
    assert history.field_origin(db_session, media.id, "identifiers").current.value == ["isbn:9780306406157"]


def test_a_media_with_no_description_records_none_so_the_first_description_can_be_undone(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="X")

    assert history.field_origin(db_session, media.id, "description").current.value is None
    assert history.field_origin(db_session, media.id, "wanted").current.value is False


def test_the_command_line_may_make_one_too(db_session):
    media = media_service.create_media(db_session, Acting.command_line(), kind="book", title="X")

    assert history.media_history(db_session, media.id).items[0].by == "cli"


# --- identifiers ---------------------------------------------------------------------------------------------------


def test_an_identifier_cannot_name_two_media_and_the_refusal_says_which_holds_it(db_session):
    first = media_service.create_media(db_session, SAM, kind="book", title="The Hobbit",
                                       identifier_pairs=[("isbn", "9780306406157")])

    with refused("identifier_held") as why:
        media_service.create_media(db_session, SAM, kind="book", title="The Hobbit (again)",
                                   identifier_pairs=[("isbn", "0-306-40615-2")])

    assert why.refusal.details["media_id"] == first.id and "The Hobbit" in why.refusal.detail
    assert why.refusal.status == 409


def test_a_refused_creation_leaves_nothing_behind(db_session):
    media_service.create_media(db_session, SAM, kind="book", title="One", identifier_pairs=[("asin", "B00ZV9PXP2")])
    counts = lambda: (db_session.scalar(select(func.count(Media.id))),  # noqa: E731
                      db_session.scalar(select(func.count(Identifier.id))),
                      db_session.scalar(select(func.count(Activity.id))))
    before = counts()

    with refused("identifier_held"):
        media_service.create_media(db_session, SAM, kind="book", title="Two",
                                   identifier_pairs=[("isbn", "9780306406157"), ("asin", "b00zv9pxp2")])
    with refused("identifier_invalid"):
        media_service.create_media(db_session, SAM, kind="book", title="Three", identifier_pairs=[("isbn", "1")])

    assert counts() == before


def test_the_same_identifier_given_twice_is_kept_once(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="X",
                                       identifier_pairs=[("isbn", "0306406152"), ("isbn", "9780306406157")])

    assert [(item.scheme, item.value) for item in media.identifiers] == [("isbn", "9780306406157")]


def test_a_media_accumulates_every_identifier_it_is_seen_under(db_session):
    media = media_service.create_media(db_session, SAM, kind="audiobook", title="Dune",
                                       identifier_pairs=[("asin", "B002V0QK4C")])

    media_service.add_identifier(db_session, SAM, media.id, "isbn", "9781427201072")
    media_service.add_identifier(db_session, SAM, media.id, "hardcover", "12345")

    assert [(item.scheme, item.value) for item in media.identifiers] == [
        ("asin", "B002V0QK4C"), ("isbn", "9781427201072"), ("hardcover", "12345")]
    origin = history.field_origin(db_session, media.id, "identifiers")
    assert len(origin.current.value) == 3 and len(origin.derived_from) == 2  # each list was derived from the one before


def test_adding_an_identifier_the_media_already_has_changes_nothing(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="X",
                                       identifier_pairs=[("isbn", "9780306406157")])
    activities = db_session.scalar(select(func.count(Activity.id)))

    media_service.add_identifier(db_session, SAM, media.id, "isbn", "0-306-40615-2")

    assert db_session.scalar(select(func.count(Activity.id))) == activities


def test_adding_an_identifier_another_media_has_is_refused(db_session):
    media_service.create_media(db_session, SAM, kind="book", title="Held", identifier_pairs=[("asin", "B002V0QK4C")])
    other = media_service.create_media(db_session, SAM, kind="audiobook", title="Other")

    with refused("identifier_held") as why:
        media_service.add_identifier(db_session, SAM, other.id, "asin", "b002v0qk4c")

    assert "Held" in why.refusal.detail and other.identifiers == []


def test_a_media_is_found_by_any_way_of_writing_its_identifier(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="X",
                                       identifier_pairs=[("isbn", "9780306406157")])

    assert media_service.find_by_identifier(db_session, "isbn", "0-306-40615-2").id == media.id
    assert media_service.find_by_identifier(db_session, "isbn", "9780804429573") is None


def test_a_media_that_is_not_there_is_refused(db_session):
    with refused("media_not_found") as why:
        media_service.get(db_session, 99)
    assert why.refusal.status == 404
    with refused("media_not_found"):
        media_service.add_identifier(db_session, SAM, 99, "isbn", "9780306406157")


# --- lists and copies ----------------------------------------------------------------------------------------------


def test_media_are_listed_in_the_order_they_were_made_a_page_at_a_time_and_by_kind(db_session):
    for number in range(5):
        media_service.create_media(db_session, SAM, kind="book" if number % 2 == 0 else "audiobook",
                                   title=f"Title {number}")

    first = media_service.list_media(db_session, params=PageParams(limit=2))
    second = media_service.list_media(db_session, params=PageParams(limit=2, cursor=first.next_cursor))
    last = media_service.list_media(db_session, params=PageParams(limit=2, cursor=second.next_cursor))
    audio = media_service.list_media(db_session, kind="audiobook")

    assert [media.title for media in first.items + second.items + last.items] == [f"Title {n}" for n in range(5)]
    assert last.next_cursor is None
    assert [media.title for media in audio.items] == ["Title 1", "Title 3"]
    with refused("media_kind_invalid"):
        media_service.list_media(db_session, kind="comic")


def test_a_copy_and_its_parts_hang_off_a_media_and_a_media_is_held_when_it_has_one(db_session):
    media = media_service.create_media(db_session, SAM, kind="audiobook", title="Dune")
    copy = Copy(media_id=media.id, format="m4b", state="organized", added_at=media.created_at, runtime_seconds=3600)
    db_session.add(copy)
    db_session.flush()
    db_session.add_all([Part(copy_id=copy.id, position=2, path="b.m4b", size=10, content_hash="b" * 64),
                        Part(copy_id=copy.id, position=1, path="a.m4b", size=20, duration_seconds=30,
                             content_hash="a" * 64)])
    db_session.flush()
    db_session.refresh(media)
    db_session.refresh(copy)

    assert [item.id for item in media.copies] == [copy.id]
    assert [part.path for part in copy.parts] == ["a.m4b", "b.m4b"]


# --- the API -------------------------------------------------------------------------------------------------------


@pytest.fixture
def house(ready_app, add_member, sign_in, csrf_token):
    """Ana and Sam, and a read-write and a read-only key for Sam."""
    app = ready_app
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    assert sign_in(browser, "Sam").status_code == 303

    def make(label, scope):
        token = csrf_token(browser, "/account")
        browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    return app, {"rw": make("writer", "read_write"), "ro": make("reader", "read_only")}


def api(app, key, method, path, **kwargs):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return app.test_client().open(path, method=method, headers=headers, **kwargs)


def test_a_read_write_key_makes_a_media_and_reads_it_back(house):
    app, keys = house

    made = api(app, keys["rw"], "POST", "/api/v1/media", json={
        "kind": "book", "title": "The Hobbit", "authors": ["J. R. R. Tolkien"], "description": "There and back.",
        "identifiers": [{"scheme": "isbn", "value": "0-306-40615-2"}], "wanted": True})

    assert made.status_code == 201, made.get_data(as_text=True)
    body = made.get_json()
    assert body == {"id": body["id"], "kind": "book", "title": "The Hobbit", "authors": ["J. R. R. Tolkien"],
                    "description": "There and back.", "wanted": True, "unverified": True, "held": False,
                    "identifiers": [{"scheme": "isbn", "value": "9780306406157"}], "copies": [], "series": [],
                    "chosen": [], "merged_into": None, "work": None, "same_work": [], "narrators": [],
                    "publisher": None, "year": None, "language": None}
    assert api(app, keys["ro"], "GET", f"/api/v1/media/{body['id']}").get_json() == body


def test_the_spine_says_the_media_was_made_by_sam_through_the_key(house):
    app, keys = house
    media_id = api(app, keys["rw"], "POST", "/api/v1/media", json={"kind": "book", "title": "X"}).get_json()["id"]

    with app.app_context():
        from libraryassembler.database import session_scope

        with session_scope(app) as session:
            assert history.media_history(session, media_id).items[0].by == "Sam, through key writer"


def test_a_read_only_key_cannot_make_one_and_nothing_is_made(house):
    app, keys = house

    refusal = api(app, keys["ro"], "POST", "/api/v1/media", json={"kind": "book", "title": "X"})

    assert refusal.status_code == 403 and refusal.get_json()["reason"] == "api_scope_too_small"
    assert api(app, keys["ro"], "GET", "/api/v1/media").get_json()["items"] == []


def test_no_key_is_refused_on_every_media_route(house):
    app, _ = house

    for method, path in (("GET", "/api/v1/media"), ("GET", "/api/v1/media/1"), ("POST", "/api/v1/media")):
        assert api(app, None, method, path, json={"kind": "book", "title": "X"}).status_code == 401


def test_the_api_refuses_an_identifier_another_media_has_with_409_and_the_holder(house):
    app, keys = house
    first = api(app, keys["rw"], "POST", "/api/v1/media", json={
        "kind": "book", "title": "First", "identifiers": [{"scheme": "asin", "value": "B002V0QK4C"}]}).get_json()

    again = api(app, keys["rw"], "POST", "/api/v1/media", json={
        "kind": "audiobook", "title": "Second", "identifiers": [{"scheme": "asin", "value": "b002v0qk4c"}]})

    problem = again.get_json()
    assert again.status_code == 409 and problem["reason"] == "identifier_held"
    assert problem["details"]["media_id"] == first["id"] and "First" in problem["detail"]
    assert len(api(app, keys["ro"], "GET", "/api/v1/media").get_json()["items"]) == 1


@pytest.mark.parametrize("body, status, reason", [
    ({"kind": "comic", "title": "X"}, 400, "media_kind_invalid"),
    ({"kind": "", "title": "X"}, 400, "media_kind_invalid"),
    ({"kind": "book", "title": " "}, 400, "media_title_invalid"),
    ({"kind": "book", "title": "X", "identifiers": [{"scheme": "isbn", "value": "1"}]}, 400, "identifier_invalid"),
    ({"kind": "book", "title": "X", "identifiers": [{"scheme": "oclc", "value": "1"}]}, 400, "identifier_invalid"),
])
def test_a_refused_request_is_problem_details_with_the_reason(house, body, status, reason):
    app, keys = house

    response = api(app, keys["rw"], "POST", "/api/v1/media", json=body)

    assert response.status_code == status and response.get_json()["reason"] == reason
    assert response.mimetype == "application/problem+json"


def test_a_body_that_is_not_the_schema_is_400_without_a_reason(house):
    app, keys = house

    response = api(app, keys["rw"], "POST", "/api/v1/media", json={"title": "X"})

    assert response.status_code == 400 and "reason" not in response.get_json()
    assert response.get_json()["errors"][0]["loc"] == ["kind"]


def test_a_media_that_is_not_there_is_404(house):
    app, keys = house

    response = api(app, keys["ro"], "GET", "/api/v1/media/99")

    assert response.status_code == 404 and response.get_json()["reason"] == "media_not_found"


def test_the_list_pages_with_a_cursor_and_filters_by_kind(house):
    app, keys = house
    for number in range(3):
        api(app, keys["rw"], "POST", "/api/v1/media", json={
            "kind": "audiobook" if number == 1 else "book", "title": f"T{number}"})

    page = api(app, keys["ro"], "GET", "/api/v1/media?limit=2").get_json()
    rest = api(app, keys["ro"], "GET", f"/api/v1/media?limit=2&cursor={page['next_cursor']}").get_json()
    audio = api(app, keys["ro"], "GET", "/api/v1/media?kind=audiobook").get_json()

    assert [item["title"] for item in page["items"] + rest["items"]] == ["T0", "T1", "T2"]
    assert rest["next_cursor"] is None
    assert [item["title"] for item in audio["items"]] == ["T1"]
    assert api(app, keys["ro"], "GET", "/api/v1/media?kind=comic").status_code == 400


def test_the_media_routes_are_in_the_openapi_document(house):
    app, keys = house

    document = app.test_client().get("/api/v1/openapi.json").get_json()

    assert set(document["paths"]["/api/v1/media"]) == {"get", "post"}
    assert "get" in document["paths"]["/api/v1/media/{media_id}"]


# --- #171: a provider can volunteer dozens of identifiers; that is one event, and the page folds them ----------------


def test_several_identifiers_added_at_once_are_one_history_event_naming_them(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="Dune",
                                       identifier_pairs=[("isbn", "9780306406157")])
    other = media_service.create_media(db_session, SAM, kind="audiobook", title="Other",
                                       identifier_pairs=[("asin", "B002V0QK4C")])

    def isbn(n: int) -> str:  # a valid ISBN-13 for each number: 978 + 9 digits + the check digit
        body = f"978{n:09d}"
        check = (10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(body)) % 10) % 10
        return body + str(check)

    pairs = [("isbn", isbn(n)) for n in range(1, 41)] + [
        ("isbn", "0306406152"), ("asin", "b002v0qk4c"), ("isbn", "12345"), ("openlibrary", "OL1W"),
        ("isbn", "9780306406157")]

    before = len([i for i in history.media_history(db_session, media.id).items
                  if i.kind == ActivityKind.IDENTIFIER_ADDED.value])
    _, added = media_service.add_identifiers(db_session, SAM, media.id, pairs)

    after = [i for i in history.media_history(db_session, media.id).items
             if i.kind == ActivityKind.IDENTIFIER_ADDED.value]
    assert len(added) == 41 and ("openlibrary", "OL1W") in added and ("isbn", "9780306406157") not in added
    assert ("asin", "B002V0QK4C") not in added  # another media holds it: skipped, not refused
    assert len(after) == before + 1  # one event, however many were added
    assert other.identifiers[0].value == "B002V0QK4C"
    value = history.field_origin(db_session, media.id, "identifiers").current.value
    assert len(value) == 1 + len(added)


def test_adding_nothing_new_records_nothing(db_session):
    media = media_service.create_media(db_session, SAM, kind="book", title="Dune",
                                       identifier_pairs=[("isbn", "9780306406157")])
    events = db_session.scalar(select(func.count(Activity.id)))

    _, added = media_service.add_identifiers(db_session, SAM, media.id, [("isbn", "0-306-40615-2"), ("isbn", "x")])

    assert added == [] and db_session.scalar(select(func.count(Activity.id))) == events
