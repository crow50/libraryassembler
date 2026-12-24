"""A member's edit of a field is a revision that always wins, and can be reverted (#135, spec rule 7, issue #65).

The ticket's tests: #65's failure as a regression test (a refresh after a member's edit changes nothing and History
shows both values), revert twice in a row, and an edit made through an API key says so in ``field_origin``.
"""
from __future__ import annotations

import re

import pytest
from libraryassembler.library import fields, media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Activity, Entity, history
from libraryassembler.provenance.recording import Actor, service
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.refusal import Refusal
from sqlalchemy import func, select

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
SAM_KEY = Acting(Actor.member_through_key(2, "Sam", "AbCd1234", "agent-laptop"), Role.MEMBER, Through.API, 2)
ANA = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
OPEN_LIBRARY = service("Open Library")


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


@pytest.fixture
def hobbit(db_session):
    return media_service.create_media(db_session, SAM, kind="book", title="Hobit", authors="Tolkien")


def value(session, media, field):
    return history.field_origin(session, media.id, field).current.value


# --- editing ---------------------------------------------------------------------------------------------------------


def test_an_edit_changes_the_field_and_records_a_new_value_derived_from_the_old_one(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"title": " The  Hobbit "})

    assert hobbit.title == "The Hobbit"
    origin = history.field_origin(db_session, hobbit.id, "title")
    assert (origin.current.value, origin.current.origin, origin.current.source.name) == ("The Hobbit", "person", "Ana")
    assert [step.value for step in origin.derived_from] == ["Hobit"]
    assert origin.derived_from[0].source.name == "Sam"


def test_every_editable_field_can_be_edited(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"title": "The Hobbit", "authors": ["J. R. R. Tolkien", "Rayner Unwin"],
                                             "description": "  There and back again.\n", "wanted": True})

    assert (hobbit.title, hobbit.author_names, hobbit.description, hobbit.wanted) == (
        "The Hobbit", ["J. R. R. Tolkien", "Rayner Unwin"], "There and back again.", True)
    assert value(db_session, hobbit, "authors") == ["J. R. R. Tolkien", "Rayner Unwin"]
    assert value(db_session, hobbit, "wanted") is True


def test_a_description_can_be_cleared(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"description": "Text."})
    fields.edit(db_session, ANA, hobbit.id, {"description": "  "})

    assert hobbit.description is None and value(db_session, hobbit, "description") is None


def test_an_edit_that_changes_nothing_records_nothing(db_session, hobbit):
    activities = db_session.scalar(select(func.count(Activity.id)))

    fields.edit(db_session, ANA, hobbit.id, {"title": "Hobit", "authors": "Tolkien", "wanted": False,
                                             "description": ""})

    assert db_session.scalar(select(func.count(Activity.id))) == activities


@pytest.mark.parametrize("changes, code", [
    ({"title": "  "}, "media_title_invalid"),
    ({"title": None}, "media_title_invalid"),
    ({"wanted": "yes"}, "media_field_invalid"),
    ({"authors": 5}, "media_field_invalid"),
    ({"description": 5}, "media_field_invalid"),
    ({"identifiers": []}, "media_field_invalid"),
    ({"kind": "audiobook"}, "media_field_invalid"),
])
def test_a_value_that_will_not_do_is_refused_and_nothing_else_in_the_request_is_written(
        db_session, hobbit, changes, code):
    activities = db_session.scalar(select(func.count(Activity.id)))

    with refused(code):
        fields.edit(db_session, ANA, hobbit.id, {"authors": "Someone Else", **changes})

    assert hobbit.author_names == ["Tolkien"]
    assert db_session.scalar(select(func.count(Activity.id))) == activities


def test_editing_a_media_that_is_not_there_is_refused(db_session):
    with refused("media_not_found"):
        fields.edit(db_session, ANA, 99, {"title": "X"})


def test_an_edit_through_an_api_key_says_so_in_the_origin_of_the_field(db_session, hobbit):
    fields.edit(db_session, SAM_KEY, hobbit.id, {"title": "The Hobbit"})

    current = history.field_origin(db_session, hobbit.id, "title").current
    assert current.through == "api"
    assert (current.source.name, current.key.name) == ("Sam", "agent-laptop")
    edit = [item for item in history.media_history(db_session, hobbit.id).items
            if item.kind == ActivityKind.METADATA_EDIT.value]
    assert [item.by for item in edit] == ["Sam, through key agent-laptop"]


# --- reverting -------------------------------------------------------------------------------------------------------


def test_a_field_reverts_twice_in_a_row_to_where_it_began_and_then_there_is_nothing_to_revert(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"title": "The Hobbit"})
    fields.edit(db_session, ANA, hobbit.id, {"title": "The Hobbit, or There and Back Again"})

    fields.revert(db_session, ANA, hobbit.id, "title")
    assert hobbit.title == "The Hobbit" and value(db_session, hobbit, "title") == "The Hobbit"
    fields.revert(db_session, ANA, hobbit.id, "title")
    assert hobbit.title == "Hobit" and value(db_session, hobbit, "title") == "Hobit"

    with refused("media_nothing_to_revert") as why:
        fields.revert(db_session, ANA, hobbit.id, "title")
    assert "title" in why.refusal.detail and why.refusal.status == 409
    assert hobbit.title == "Hobit"


def test_a_revert_is_a_new_activity_that_invalidates_the_edit_and_the_edit_stays_in_history(db_session, hobbit):
    fields.edit(db_session, SAM, hobbit.id, {"title": "The Hobbit"})

    fields.revert(db_session, ANA, hobbit.id, "title")

    items = history.media_history(db_session, hobbit.id).items
    kinds = [item.kind for item in items]
    assert kinds.count(ActivityKind.METADATA_EDIT.value) == 1 and kinds[0] == ActivityKind.UNDO.value
    assert items[0].by == "Ana"
    edit = db_session.scalar(select(Activity).where(Activity.kind == ActivityKind.METADATA_EDIT.value))
    assert edit.invalidated_by_id is not None
    kept = db_session.scalars(select(Entity).where(Entity.subject_id == f"media:{hobbit.id}",
                                                   Entity.attributes["field"].as_string() == "title")).all()
    assert sorted(entity.attributes["value"] for entity in kept) == ["Hobit", "The Hobbit"]


def test_an_edit_after_a_revert_derives_from_the_value_that_is_current(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"title": "A"})
    fields.revert(db_session, ANA, hobbit.id, "title")
    fields.edit(db_session, ANA, hobbit.id, {"title": "B"})

    origin = history.field_origin(db_session, hobbit.id, "title")

    assert origin.current.value == "B" and [step.value for step in origin.derived_from] == ["Hobit"]
    fields.revert(db_session, ANA, hobbit.id, "title")
    assert hobbit.title == "Hobit"


def test_every_editable_field_reverts_including_authors_and_wanted(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"authors": ["A", "B"], "wanted": True, "description": "D"})

    for field in ("authors", "wanted", "description"):
        fields.revert(db_session, ANA, hobbit.id, field)

    assert (hobbit.author_names, hobbit.wanted, hobbit.description) == (["Tolkien"], False, None)


def test_a_field_that_cannot_be_edited_cannot_be_reverted(db_session, hobbit):
    with refused("media_field_invalid"):
        fields.revert(db_session, ANA, hobbit.id, "identifiers")
    with refused("media_not_found"):
        fields.revert(db_session, ANA, 99, "title")


# --- issue #65: a provider's refresh never overwrites a member ------------------------------------------------------


def test_a_refresh_after_a_members_edit_changes_nothing_and_history_shows_both_values(db_session, hobbit):
    fields.edit(db_session, ANA, hobbit.id, {"title": "The Hobbit", "authors": ["J. R. R. Tolkien"]})
    activities = db_session.scalar(select(func.count(Activity.id)))

    applied = [fields.apply_provider_value(db_session, hobbit.id, "title", "The Hobbit: Or There and Back Again",
                                           OPEN_LIBRARY),
               fields.apply_provider_value(db_session, hobbit.id, "authors", ["John Ronald Reuel Tolkien"],
                                           OPEN_LIBRARY)]

    assert applied == [False, False]
    assert (hobbit.title, hobbit.author_names) == ("The Hobbit", ["J. R. R. Tolkien"])
    assert db_session.scalar(select(func.count(Activity.id))) == activities
    origin = history.field_origin(db_session, hobbit.id, "title")
    assert origin.current.value == "The Hobbit" and [step.value for step in origin.derived_from] == ["Hobit"]


def test_a_value_typed_when_the_media_was_made_is_a_members_too(db_session, hobbit):
    assert fields.apply_provider_value(db_session, hobbit.id, "title", "The Hobbit", OPEN_LIBRARY) is False
    assert fields.apply_provider_value(db_session, hobbit.id, "authors", ["J. R. R. Tolkien"], OPEN_LIBRARY) is False
    assert (hobbit.title, hobbit.author_names) == ("Hobit", ["Tolkien"])


def test_a_field_left_empty_when_the_media_was_made_is_not_a_members_so_a_provider_fills_it(db_session):
    bare = media_service.create_media(db_session, SAM, kind="book", title="Bare")

    assert fields.apply_provider_value(db_session, bare.id, "authors", ["Someone"], OPEN_LIBRARY)
    assert bare.author_names == ["Someone"]


def test_a_provider_fills_a_field_no_member_has_set_and_History_says_which_provider(db_session, hobbit):
    assert fields.apply_provider_value(db_session, hobbit.id, "description", "A hobbit sets out.", OPEN_LIBRARY)

    current = history.field_origin(db_session, hobbit.id, "description").current
    assert hobbit.description == "A hobbit sets out."
    assert (current.origin, current.source.name, current.through) == ("provider", "Open Library", "background")
    assert history.media_history(db_session, hobbit.id).items[0].by == "metadata"


def test_a_provider_may_change_what_a_provider_set_but_not_what_a_member_set_after(db_session, hobbit):
    fields.apply_provider_value(db_session, hobbit.id, "description", "First.", OPEN_LIBRARY)
    assert fields.apply_provider_value(db_session, hobbit.id, "description", "Second.", service("Audnexus"))
    assert fields.apply_provider_value(db_session, hobbit.id, "description", "Second.", service("Audnexus")) is False
    fields.edit(db_session, ANA, hobbit.id, {"description": "Mine."})

    assert fields.apply_provider_value(db_session, hobbit.id, "description", "Third.", OPEN_LIBRARY) is False
    assert hobbit.description == "Mine."
    origin = history.field_origin(db_session, hobbit.id, "description")
    assert [step.value for step in origin.derived_from] == ["Second.", "First.", None]


def test_after_a_member_reverts_their_edit_a_provider_may_fill_in_again(db_session, hobbit):
    fields.apply_provider_value(db_session, hobbit.id, "description", "Provider.", OPEN_LIBRARY)
    fields.edit(db_session, ANA, hobbit.id, {"description": "Mine."})
    fields.revert(db_session, ANA, hobbit.id, "description")

    assert hobbit.description == "Provider."
    assert fields.apply_provider_value(db_session, hobbit.id, "description", "Newer.", OPEN_LIBRARY)


def test_a_description_a_member_cleared_on_purpose_stays_cleared(db_session, hobbit):
    fields.apply_provider_value(db_session, hobbit.id, "description", "Provider.", OPEN_LIBRARY)
    fields.edit(db_session, ANA, hobbit.id, {"description": ""})

    assert fields.apply_provider_value(db_session, hobbit.id, "description", "Again.", OPEN_LIBRARY) is False
    assert hobbit.description is None


def test_a_provider_cannot_set_whether_a_media_is_wanted(db_session, hobbit):
    with refused("media_field_invalid"):
        fields.apply_provider_value(db_session, hobbit.id, "wanted", True, OPEN_LIBRARY)


# --- the API -------------------------------------------------------------------------------------------------------


@pytest.fixture
def house(ready_app, add_member, sign_in, csrf_token):
    app = ready_app
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    assert sign_in(browser, "Sam").status_code == 303

    def make(label, scope):
        token = csrf_token(browser, "/account")
        browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    keys = {"rw": make("writer", "read_write"), "ro": make("reader", "read_only")}
    made = api(app, keys["rw"], "POST", "/api/v1/media",
               json={"kind": "book", "title": "Hobit", "authors": ["Tolkien"]})
    return app, keys, made.get_json()["id"]


def api(app, key, method, path, **kwargs):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return app.test_client().open(path, method=method, headers=headers, **kwargs)


def test_patch_changes_only_the_fields_it_names_and_returns_the_media(house):
    app, keys, media_id = house

    response = api(app, keys["rw"], "PATCH", f"/api/v1/media/{media_id}", json={"title": "The Hobbit", "wanted": True})

    body = response.get_json()
    assert response.status_code == 200
    assert (body["title"], body["authors"], body["wanted"]) == ("The Hobbit", ["Tolkien"], True)


def test_patch_with_null_clears_a_description_and_an_empty_patch_changes_nothing(house):
    app, keys, media_id = house
    url = f"/api/v1/media/{media_id}"
    api(app, keys["rw"], "PATCH", url, json={"description": "Text."})

    assert api(app, keys["rw"], "PATCH", url, json={}).get_json()["description"] == "Text."
    assert api(app, keys["rw"], "PATCH", url, json={"description": None}).get_json()["description"] is None


def test_revert_over_the_api_twice_then_409(house):
    app, keys, media_id = house
    url = f"/api/v1/media/{media_id}"
    api(app, keys["rw"], "PATCH", url, json={"title": "One"})
    api(app, keys["rw"], "PATCH", url, json={"title": "Two"})

    first = api(app, keys["rw"], "POST", url + "/fields/title/revert")
    second = api(app, keys["rw"], "POST", url + "/fields/title/revert")
    third = api(app, keys["rw"], "POST", url + "/fields/title/revert")

    assert [first.get_json()["title"], second.get_json()["title"]] == ["One", "Hobit"]
    assert third.status_code == 409 and third.get_json()["reason"] == "media_nothing_to_revert"


@pytest.mark.parametrize("method, path, body", [
    ("PATCH", "/api/v1/media/{id}", {"title": "X"}),
    ("POST", "/api/v1/media/{id}/fields/title/revert", None),
])
def test_a_read_only_key_cannot_edit_or_revert(house, method, path, body):
    app, keys, media_id = house

    response = api(app, keys["ro"], method, path.format(id=media_id), json=body)

    assert response.status_code == 403 and response.get_json()["reason"] == "api_scope_too_small"
    assert api(app, keys["ro"], "GET", f"/api/v1/media/{media_id}").get_json()["title"] == "Hobit"


def test_the_api_refuses_what_the_service_refuses_with_the_reason(house):
    app, keys, media_id = house
    url = f"/api/v1/media/{media_id}"

    cases = [
        (api(app, keys["rw"], "PATCH", url, json={"title": " "}), 400, "media_title_invalid"),
        (api(app, keys["rw"], "PATCH", url, json={"wanted": None}), 400, "media_field_invalid"),
        (api(app, keys["rw"], "PATCH", "/api/v1/media/99", json={"title": "X"}), 404, "media_not_found"),
        (api(app, keys["rw"], "POST", url + "/fields/kind/revert"), 400, "media_field_invalid"),
        (api(app, keys["rw"], "POST", "/api/v1/media/99/fields/title/revert"), 404, "media_not_found"),
    ]

    for response, status, reason in cases:
        assert (response.status_code, response.get_json()["reason"]) == (status, reason)
    assert api(app, keys["ro"], "GET", url).get_json()["title"] == "Hobit"


def test_the_patch_and_the_revert_are_in_the_openapi_document(house):
    app, _, _ = house

    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert "patch" in paths["/api/v1/media/{media_id}"]
    assert "post" in paths["/api/v1/media/{media_id}/fields/{field}/revert"]
