"""Series, series membership and the linking rule (#136, spec 4.5).

The ticket's tests: each branch of the rule (a provider id, a name with an overlapping author, a new series), two
same-named series by different authors stay apart, and a media has at most one primary series.
"""
from __future__ import annotations

import re

import pytest
from libraryassembler.api.schemas import PageParams
from libraryassembler.library import media as media_service, series as series_service
from libraryassembler.library.models import Series, SeriesMembership
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Activity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.refusal import Refusal
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
Match = series_service.Match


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


def book(session, title, authors="Brandon Sanderson", kind="book"):
    return media_service.create_media(session, SAM, kind=kind, title=title, authors=authors)


# --- names -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["The Stormlight Archive", "stormlight archive", "  Stormlight-Archive!! ",
                                  "STORMLIGHT ARCHIVE"])
def test_case_punctuation_spacing_and_a_leading_the_do_not_make_a_different_series(name):
    assert series_service.key_of(name) == "stormlight archive"


def test_the_only_the_and_a_name_that_merely_starts_with_the_letters_are_kept():
    assert series_service.key_of("The") == "the"
    assert series_service.key_of("Thereafter") == "thereafter"
    assert series_service.key_of("The Hobbit") != series_service.key_of("Hobbit Hole")


@pytest.mark.parametrize("name, problem", [("", "empty"), (" ... ", "empty"), ("x" * 301, "longer than 300")])
def test_a_name_that_will_not_do_is_refused(db_session, name, problem):
    first = book(db_session, "Book")

    with refused("series_name_invalid") as why:
        series_service.link(db_session, SAM, first.id, name)

    assert problem in why.refusal.detail and db_session.scalar(select(func.count(Series.id))) == 0


# --- the rule: a provider id, then name and author, then new ---------------------------------------------------------


def test_the_first_link_makes_a_series_and_makes_it_primary(db_session):
    first = book(db_session, "The Way of Kings")

    linked = series_service.link(db_session, SAM, first.id, "The Stormlight Archive", position=1)

    assert linked.matched_by is Match.NEW
    assert (linked.series.name, linked.series.name_key) == ("The Stormlight Archive", "stormlight archive")
    assert (linked.membership.position, linked.membership.is_primary) == (1.0, True)


def test_a_provider_id_finds_the_series_whatever_it_is_called_and_whoever_wrote_it(db_session):
    first = book(db_session, "The Way of Kings")
    made = series_service.link(db_session, SAM, first.id, "Stormlight Archive", hardcover_id="1234")
    other = book(db_session, "Words of Radiance", authors="A Different Author")

    again = series_service.link(db_session, SAM, other.id, "Stormlight 2: Words", hardcover_id=" 1234 ")

    assert again.matched_by is Match.PROVIDER_ID and again.series.id == made.series.id
    assert again.series.name == "Stormlight Archive"  # the series keeps the name it was made with
    assert db_session.scalar(select(func.count(Series.id))) == 1


def test_an_audnexus_asin_works_the_same_way_and_a_missing_id_is_learned_not_replaced(db_session):
    first = book(db_session, "One")
    made = series_service.link(db_session, SAM, first.id, "Saga", audnexus_asin="b002v0qk4c")
    second = book(db_session, "Two")

    series_service.link(db_session, SAM, second.id, "Saga", hardcover_id="77", audnexus_asin="B002V0QK4C")
    third = book(db_session, "Three")
    series_service.link(db_session, SAM, third.id, "Saga", hardcover_id="88")

    assert (made.series.audnexus_asin, made.series.hardcover_id) == ("B002V0QK4C", "77")  # 88 did not replace 77
    assert db_session.scalar(select(func.count(Series.id))) == 1


def test_a_provider_id_found_first_wins_over_the_name_and_a_name_with_two_ids_for_two_series_is_refused(db_session):
    first, second = book(db_session, "One", authors="A"), book(db_session, "Two", authors="B")
    one = series_service.link(db_session, SAM, first.id, "Alpha", hardcover_id="1").series
    two = series_service.link(db_session, SAM, second.id, "Beta", audnexus_asin="B000000001").series
    third = book(db_session, "Three", authors="A")

    with refused("series_ids_disagree") as why:
        series_service.link(db_session, SAM, third.id, "Alpha", hardcover_id="1", audnexus_asin="B000000001")

    assert one.id != two.id and "Alpha" in why.refusal.detail and "Beta" in why.refusal.detail
    assert third.series_memberships == []


def test_the_same_name_and_an_overlapping_primary_author_finds_the_series(db_session):
    first = book(db_session, "The Way of Kings", authors="Brandon Sanderson")
    made = series_service.link(db_session, SAM, first.id, "The Stormlight Archive", position=1)
    second = book(db_session, "Words of Radiance", authors="brandon  sanderson; Someone Else")

    linked = series_service.link(db_session, SAM, second.id, "stormlight archive", position=2)

    assert linked.matched_by is Match.NAME_AND_AUTHOR and linked.series.id == made.series.id
    assert [entry.media.title for entry in series_service.entries(linked.series)] == [
        "The Way of Kings", "Words of Radiance"]


def test_the_same_name_by_a_different_author_is_a_different_series_never_a_merge(db_session):
    first = book(db_session, "Dragon One", authors="Author A")
    one = series_service.link(db_session, SAM, first.id, "The Dragon Series").series
    second = book(db_session, "Dragon Two", authors="Author B")

    linked = series_service.link(db_session, SAM, second.id, "Dragon Series")

    assert linked.matched_by is Match.NEW and linked.series.id != one.id
    assert db_session.scalar(select(func.count(Series.id))) == 2


def test_the_overlap_is_with_the_primary_author_of_the_media_not_any_author(db_session):
    first = book(db_session, "Dragon One", authors="Author A")
    one = series_service.link(db_session, SAM, first.id, "Dragons").series
    second = book(db_session, "Dragon Two", authors="Author B; Author A")  # Author A is only a second author

    assert series_service.link(db_session, SAM, second.id, "Dragons").series.id != one.id


def test_a_media_with_no_authors_cannot_match_by_name(db_session):
    first = book(db_session, "One")
    made = series_service.link(db_session, SAM, first.id, "Saga").series
    bare = media_service.create_media(db_session, SAM, kind="book", title="Two")

    assert series_service.link(db_session, SAM, bare.id, "Saga").series.id != made.id


def test_a_series_spans_kinds_an_audiobook_and_its_book_share_one(db_session):
    paper = book(db_session, "The Way of Kings")
    audio = book(db_session, "The Way of Kings", kind="audiobook")
    made = series_service.link(db_session, SAM, paper.id, "Stormlight").series

    linked = series_service.link(db_session, SAM, audio.id, "Stormlight")

    assert linked.series.id == made.id
    assert sorted(entry.media.kind for entry in series_service.entries(made)) == ["audiobook", "book"]


# --- places and the primary series -----------------------------------------------------------------------------------


def test_a_place_may_be_a_decimal_and_an_omnibus_covers_a_range(db_session):
    novella, omnibus = book(db_session, "Edgedancer"), book(db_session, "Books 1-3")

    first = series_service.link(db_session, SAM, novella.id, "Cosmere", position=2.5)
    second = series_service.link(db_session, SAM, omnibus.id, "Cosmere", position=1, position_end=3)

    assert (first.membership.position, first.membership.position_end) == (2.5, None)
    assert (second.membership.position, second.membership.position_end) == (1.0, 3.0)


@pytest.mark.parametrize("kwargs", [{"position": -1}, {"position": 1e9}, {"position": "1"}, {"position": True},
                                    {"position": 3, "position_end": 2}, {"position_end": 2}])
def test_a_place_that_will_not_do_is_refused_before_anything_is_written(db_session, kwargs):
    first = book(db_session, "One")

    with refused("series_position_invalid"):
        series_service.link(db_session, SAM, first.id, "Saga", **kwargs)

    assert db_session.scalar(select(func.count(Series.id))) == 0 and first.series_memberships == []


def test_entries_come_in_reading_order_with_those_that_have_no_place_last(db_session):
    series_id = None
    for title, place in [("Charlie", 2), ("Zed", None), ("Alpha", 1.5), ("Bravo", None), ("Delta", 1)]:
        linked = series_service.link(db_session, SAM, book(db_session, title).id, "Saga", position=place)
        series_id = linked.series.id

    assert [entry.media.title for entry in series_service.entries(series_service.get(db_session, series_id))] == [
        "Delta", "Alpha", "Charlie", "Bravo", "Zed"]


def test_a_media_has_one_primary_series_the_first_unless_another_is_made_primary(db_session):
    first = book(db_session, "One")
    saga = series_service.link(db_session, SAM, first.id, "Saga")
    cosmere = series_service.link(db_session, SAM, first.id, "Cosmere")

    assert (saga.membership.is_primary, cosmere.membership.is_primary) == (True, False)

    series_service.link(db_session, SAM, first.id, "Cosmere", primary=True)
    db_session.refresh(first)

    assert [(entry.series.name, entry.is_primary) for entry in first.series_memberships] == [
        ("Saga", False), ("Cosmere", True)]
    series_service.link(db_session, SAM, first.id, "Saga", primary=True)  # and back, whichever order they are stored in
    db_session.refresh(first)
    assert [entry.is_primary for entry in first.series_memberships] == [True, False]


def test_the_database_itself_refuses_a_second_primary_series(db_session):
    first = book(db_session, "One")
    series_service.link(db_session, SAM, first.id, "Saga")
    other = Series(name="Other", name_key="other", created_at=first.created_at)
    db_session.add(other)
    db_session.flush()

    db_session.add(SeriesMembership(media_id=first.id, series_id=other.id, is_primary=True,
                                    created_at=first.created_at))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_linking_again_changes_the_place_and_records_nothing_when_nothing_changed(db_session):
    first = book(db_session, "One")
    series_service.link(db_session, SAM, first.id, "Saga", position=1)
    activities = db_session.scalar(select(func.count(Activity.id)))

    series_service.link(db_session, SAM, first.id, "Saga")
    assert db_session.scalar(select(func.count(Activity.id))) == activities
    moved = series_service.link(db_session, SAM, first.id, "Saga", position=4)

    assert moved.membership.position == 4.0 and len(first.series_memberships) == 1
    assert db_session.scalar(select(func.count(Activity.id))) == activities + 1


def test_linking_is_recorded_with_who_did_it_and_each_value_derives_from_the_last(db_session):
    first = book(db_session, "One")
    series_service.link(db_session, SAM, first.id, "Saga", position=1)
    series_service.link(db_session, SAM, first.id, "Cosmere", position=7)

    items = [item for item in history.media_history(db_session, first.id).items
             if item.kind == ActivityKind.SERIES_LINKED.value]
    origin = history.field_origin(db_session, first.id, "series")

    assert [item.by for item in items] == ["Sam", "Sam"]
    assert [entry["name"] for entry in origin.current.value] == ["Saga", "Cosmere"]
    assert len(origin.derived_from) == 1 and [e["name"] for e in origin.derived_from[0].value] == ["Saga"]


def test_a_refused_link_leaves_nothing_behind(db_session):
    first = book(db_session, "One")
    activities = db_session.scalar(select(func.count(Activity.id)))

    with refused("series_position_invalid"):
        series_service.link(db_session, SAM, first.id, "Saga", position=-3)
    with refused("identifier_invalid"):
        series_service.link(db_session, SAM, first.id, "Saga", audnexus_asin="nope")
    with refused("media_not_found"):
        series_service.link(db_session, SAM, 99, "Saga")

    assert db_session.scalar(select(func.count(Activity.id))) == activities
    assert db_session.scalar(select(func.count(Series.id))) == 0


def test_series_are_listed_in_the_order_they_were_made_a_page_at_a_time(db_session):
    for number in range(3):
        series_service.link(db_session, SAM, book(db_session, f"B{number}", authors=f"A{number}").id, f"S{number}")

    first = series_service.list_series(db_session, PageParams(limit=2))
    rest = series_service.list_series(db_session, PageParams(limit=2, cursor=first.next_cursor))

    assert [series.name for series in first.items + rest.items] == ["S0", "S1", "S2"] and rest.next_cursor is None
    with refused("series_not_found"):
        series_service.get(db_session, 99)


# --- the API -------------------------------------------------------------------------------------------------------


@pytest.fixture
def house(ready_app, add_member, sign_in, csrf_token):
    app = ready_app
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


def make_media(app, keys, title, authors=("Brandon Sanderson",)):
    body = {"kind": "book", "title": title, "authors": list(authors)}
    return api(app, keys["rw"], "POST", "/api/v1/media", json=body).get_json()["id"]


def test_linking_over_the_api_finds_the_series_by_the_rule_and_the_media_shows_its_series(house):
    app, keys = house
    one, two = make_media(app, keys, "The Way of Kings"), make_media(app, keys, "Words of Radiance")

    first = api(app, keys["rw"], "POST", f"/api/v1/media/{one}/series", json={"name": "Stormlight", "position": 1})
    second = api(app, keys["rw"], "POST", f"/api/v1/media/{two}/series",
                 json={"name": "the stormlight", "position": 2})

    assert (first.status_code, first.get_json()["matched_by"]) == (200, "new")
    body = second.get_json()
    assert body["matched_by"] == "name_and_author"
    assert [(entry["title"], entry["position"]) for entry in body["series"]["entries"]] == [
        ("The Way of Kings", 1.0), ("Words of Radiance", 2.0)]
    shown = api(app, keys["ro"], "GET", f"/api/v1/media/{two}").get_json()["series"]
    assert shown == [{"series_id": body["series"]["id"], "name": "Stormlight", "position": 2.0, "position_end": None,
                      "primary": True}]


def test_series_are_read_singly_and_in_pages(house):
    app, keys = house
    for number in range(3):
        media_id = make_media(app, keys, f"B{number}", authors=(f"A{number}",))
        api(app, keys["rw"], "POST", f"/api/v1/media/{media_id}/series", json={"name": f"S{number}"})

    page = api(app, keys["ro"], "GET", "/api/v1/series?limit=2").get_json()
    rest = api(app, keys["ro"], "GET", f"/api/v1/series?limit=2&cursor={page['next_cursor']}").get_json()
    one = api(app, keys["ro"], "GET", f"/api/v1/series/{page['items'][0]['id']}").get_json()

    assert [item["name"] for item in page["items"] + rest["items"]] == ["S0", "S1", "S2"]
    assert one["entries"][0]["title"] == "B0" and one["hardcover_id"] is None


def test_a_read_only_key_cannot_link_and_no_key_reads_nothing(house):
    app, keys = house
    media_id = make_media(app, keys, "One")

    refusal = api(app, keys["ro"], "POST", f"/api/v1/media/{media_id}/series", json={"name": "Saga"})

    assert refusal.status_code == 403 and refusal.get_json()["reason"] == "api_scope_too_small"
    assert api(app, keys["ro"], "GET", "/api/v1/series").get_json()["items"] == []
    assert api(app, None, "GET", "/api/v1/series").status_code == 401


@pytest.mark.parametrize("path, body, status, reason", [
    ("/api/v1/media/{id}/series", {"name": " "}, 400, "series_name_invalid"),
    ("/api/v1/media/{id}/series", {"name": "S", "position": -2}, 400, "series_position_invalid"),
    ("/api/v1/media/{id}/series", {"name": "S", "audnexus_asin": "x"}, 400, "identifier_invalid"),
    ("/api/v1/media/99/series", {"name": "S"}, 404, "media_not_found"),
])
def test_refusals_are_problem_details_with_the_reason(house, path, body, status, reason):
    app, keys = house
    media_id = make_media(app, keys, "One")

    response = api(app, keys["rw"], "POST", path.format(id=media_id), json=body)

    assert (response.status_code, response.get_json()["reason"]) == (status, reason)


def test_a_series_that_is_not_there_is_404(house):
    app, keys = house

    assert api(app, keys["ro"], "GET", "/api/v1/series/99").get_json()["reason"] == "series_not_found"


def test_the_series_routes_are_in_the_openapi_document(house):
    app, _ = house

    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert {"/api/v1/series", "/api/v1/series/{series_id}", "/api/v1/media/{media_id}/series"} <= set(paths)


# --- editing by hand and taking back (#266) -------------------------------------------------------------------------


def test_a_place_can_be_changed_a_series_left_and_the_series_taken_back_to_the_one_before(db_session):
    first = book(db_session, "The Way of Kings")
    series_service.link(db_session, SAM, first.id, "The Stormlight Archive", position=1)
    series_service.link(db_session, SAM, first.id, "Cosmere", position=3, primary=True)
    stormlight = db_session.scalars(select(Series).where(Series.name == "The Stormlight Archive")).one()

    series_service.link(db_session, SAM, first.id, "The Stormlight Archive", position=2)  # change the place
    assert {entry.series.name: entry.position for entry in first.series_memberships} == {
        "The Stormlight Archive": 2.0, "Cosmere": 3.0}

    series_service.unlink(db_session, SAM, first.id, stormlight.id)
    assert [entry.series.name for entry in first.series_memberships] == ["Cosmere"]
    assert db_session.get(Series, stormlight.id) is not None  # the series stays

    series_service.revert(db_session, SAM, first.id)  # back to both, at the places before the leaving
    assert {entry.series.name: entry.position for entry in first.series_memberships} == {
        "The Stormlight Archive": 2.0, "Cosmere": 3.0}
    assert sum(1 for entry in first.series_memberships if entry.is_primary) == 1


def test_leaving_a_series_it_is_not_in_and_taking_back_with_nothing_before_are_refused(db_session):
    first = book(db_session, "The Way of Kings")
    other = series_service.link(db_session, SAM, book(db_session, "Elantris").id, "Cosmere").series

    with refused("series_not_linked"):
        series_service.unlink(db_session, SAM, first.id, other.id)
    with refused("media_nothing_to_revert"):
        series_service.revert(db_session, SAM, first.id)


def test_the_primary_passes_to_another_place_when_the_primary_one_is_left(db_session):
    first = book(db_session, "The Way of Kings")
    one = series_service.link(db_session, SAM, first.id, "The Stormlight Archive", position=1).series
    series_service.link(db_session, SAM, first.id, "Cosmere", position=3)

    series_service.unlink(db_session, SAM, first.id, one.id)

    assert [(entry.series.name, entry.is_primary) for entry in first.series_memberships] == [("Cosmere", True)]
