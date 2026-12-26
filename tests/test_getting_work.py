"""Getting a work as an ebook, an audiobook or both (#230): each format its own media on the same work, one ISBN for
the ebook and none for the audiobook, the series linked for both, a held media never re-wanted, and the same through
the API and the want list queue."""
from __future__ import annotations

import pytest
from libraryassembler.finding import getting
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Media, Series
from libraryassembler.members import Acting, Role
from libraryassembler.metadata.providers import Record
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from sqlalchemy import func, select

from test_recycle import house, library  # noqa: F401  (fixtures)

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
ADA = "Ada Quill"


def pick(title="Lantern Hill", work="OL1W", isbns=("9780765326355", "9780575099036"), **more):
    series = {"series": "The Lantern Wars", "series_position": 1.0, "series_key": "OL900L"}
    return Record(provider="Fake Library", title=title, authors=[ADA],
                  identifiers=[("openlibrary", work)] + [("isbn", value) for value in isbns], **{**series, **more})


@pytest.fixture
def session(library):  # noqa: F811
    app, session, _ = library
    with app.app_context():
        yield session


def test_both_formats_make_two_media_on_one_work_wanted_and_in_one_series(session):
    both = getting.get_work(session, SAM, pick(), ["audiobook", "book"])

    assert [(one.kind, one.result) for one in both] == [("book", "made"), ("audiobook", "made")]
    ebook, audio = both[0].media, both[1].media
    assert ebook.work == audio.work == "openlibrary:OL1W" and ebook.id != audio.id
    assert ebook.wanted and audio.wanted
    assert [(i.scheme, i.value) for i in ebook.identifiers] == [("isbn", "9780575099036")]  # one, the lowest
    assert audio.identifiers == []
    assert [m.series_id for m in ebook.series_memberships] == [m.series_id for m in audio.series_memberships]
    [membership] = ebook.series_memberships
    assert membership.position == 1.0 and membership.series.openlibrary_key == "OL900L"
    assert membership.series.name == "The Lantern Wars"
    assert session.scalar(select(func.count(Series.id))) == 1
    assert [other.id for other in getting.siblings(session, ebook)] == [audio.id]


def test_one_format_alone_and_the_other_later_join_the_same_work(session):
    first = getting.get_work(session, SAM, pick(), ["audiobook"])
    later = getting.get_work(session, SAM, pick(), ["book", "audiobook"])

    assert [(one.kind, one.result) for one in first] == [("audiobook", "made")]
    assert [(one.kind, one.result) for one in later] == [("book", "made"), ("audiobook", "already wanted")]
    assert later[1].media.id == first[0].media.id and later[0].media.work == first[0].media.work
    assert session.scalar(select(func.count(Series.id))) == 1


def test_a_held_media_is_never_re_wanted_and_an_unwanted_one_is_wanted_again(session):
    from libraryassembler.library import fields
    from libraryassembler.library.models import Copy
    from datetime import datetime, timezone

    made = getting.get_work(session, SAM, pick(), ["book"])[0].media
    session.add(Copy(media_id=made.id, format="epub", state="organized", added_at=datetime.now(timezone.utc)))
    session.flush()
    session.refresh(made)
    assert getting.get_work(session, SAM, pick(), ["book"])[0].result == "held"

    audio = getting.get_work(session, SAM, pick(), ["audiobook"])[0].media
    fields.edit(session, SAM, audio.id, {"wanted": False})
    again = getting.get_work(session, SAM, pick(), ["audiobook"])[0]
    assert (again.result, again.media.id, again.media.wanted) == ("wanted", audio.id, True)


def test_a_media_added_by_hand_is_found_by_title_and_authors_not_made_twice(session):
    by_hand = media_service.create_media(session, SAM, kind="book", title="Lantern Hill", authors=[ADA])

    [got] = getting.get_work(session, SAM, pick(), ["book"])

    assert (got.result, got.media.id) == ("wanted", by_hand.id) and by_hand.wanted
    assert session.scalar(select(func.count(Media.id))) == 1
    assert [m.series.name for m in by_hand.series_memberships] == ["The Lantern Wars"]  # and it joined the series


def test_a_series_the_household_chose_is_not_moved_by_a_pick(session):
    from libraryassembler.library import series as series_service

    mine = media_service.create_media(session, SAM, kind="book", title="Lantern Hill", authors=[ADA])
    series_service.link(session, SAM, mine.id, "My Own Name", position=7)

    getting.get_work(session, SAM, pick(), ["book"])

    [entry] = mine.series_memberships
    assert (entry.series.name, entry.position) == ("My Own Name", 7.0)


def test_an_isbn_another_media_holds_is_left_off_not_refused(session):
    media_service.create_media(session, SAM, kind="audiobook", title="Elsewhere", authors=["X"],
                               identifier_pairs=[("isbn", "9780575099036")])

    [got] = getting.get_work(session, SAM, pick(), ["book"])

    assert got.result == "made" and got.media.identifiers == []


def test_a_pick_with_no_series_or_no_work_still_works(session):
    record = Record(provider="Audnexus", title="Spoken Lantern", authors=[ADA], identifiers=[("asin", "B0036EJ8GY")])

    [got] = getting.get_work(session, SAM, record, ["audiobook"])

    assert got.media.work is None and [(i.scheme, i.value) for i in got.media.identifiers] == [("asin", "B0036EJ8GY")]
    assert got.media.series_memberships == []


@pytest.mark.parametrize("formats", [[], ["comic"], ["book", "tape"]])
def test_formats_that_are_none_or_unknown_are_refused_before_anything_is_written(session, formats):
    with pytest.raises(Refusal) as refusal:
        getting.get_work(session, SAM, pick(), formats)

    assert refusal.value.code == "media_kind_invalid" and session.scalar(select(func.count(Media.id))) == 0


def test_the_want_list_queue_makes_media_the_same_way(session):
    from libraryassembler.wantlists import queue

    made = queue._make(session, SAM, "book", pick())

    assert made.result == "made" and made.media.work == "openlibrary:OL1W" and len(made.media.identifiers) == 1


# --- the API and the page ---------------------------------------------------------------------------------------------


def call(app, key, method, path, **kwargs):
    return getattr(app.test_client(), method)(f"/api/v1{path}", headers={"Authorization": f"Bearer {key}"}, **kwargs)


def test_a_request_with_formats_makes_each_and_the_media_say_they_share_a_work(house):  # noqa: F811
    app, clients, tmp, writer, reader = house
    body = {"title": "Lantern Hill", "authors": [ADA], "formats": ["book", "audiobook"], "work": "openlibrary:OL1W",
            "isbn": "9780575099036", "series": "The Lantern Wars", "series_position": 1, "series_key": "OL900L"}

    made = call(app, writer, "post", "/requests", json=body)
    again = call(app, writer, "post", "/requests", json=body)

    assert made.status_code == 200
    first = made.get_json()
    assert [(one["kind"], one["result"]) for one in first["results"]] == [("book", "made"), ("audiobook", "made")]
    ebook, audio = (one["media"] for one in first["results"])
    assert ebook["work"] == audio["work"] == "openlibrary:OL1W" and ebook["same_work"] == [audio["id"]]
    assert ebook["series"][0]["name"] == "The Lantern Wars" and audio["identifiers"] == []
    assert [one["result"] for one in again.get_json()["results"]] == ["already wanted", "already wanted"]
    assert call(app, reader, "post", "/requests", json=body).status_code == 403
    one = call(app, reader, "get", f"/media/{ebook['id']}").get_json()
    assert one["same_work"] == [audio["id"]]
    refused = call(app, writer, "post", "/requests", json={**body, "formats": ["tape"]})
    assert refused.get_json()["reason"] == "media_kind_invalid"


def test_the_media_page_links_the_other_format(house):  # noqa: F811
    app, clients, tmp, writer, reader = house
    body = {"title": "Lantern Hill", "authors": [ADA], "formats": ["book", "audiobook"], "work": "openlibrary:OL1W"}
    made = call(app, writer, "post", "/requests", json=body).get_json()
    ebook, audio = (one["media"] for one in made["results"])

    page = clients["Sam"].get(f"/media/{ebook['id']}").get_data(as_text=True)

    assert "The same work, as" in page and f'/media/{audio["id"]}"' in page and "an audiobook" in page
