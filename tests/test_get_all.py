"""Get all N (#232): a whole series as ebooks, audiobooks or both. A plan wants nothing; a confirmation makes one want
list per format, queues what is not held or wanted, and records that the series is wanted; the queue then makes each
media the way a pick does. Pages and API."""
from __future__ import annotations

import html
from datetime import datetime, timezone

import pytest
from libraryassembler.finding import wholeseries
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Media, SeriesWant
from libraryassembler.metadata import service
from libraryassembler.refusal import Refusal
from libraryassembler.wantlists import queue
from libraryassembler.wantlists.models import WantList
from sqlalchemy import select

from test_finding_search import ADA, SAM, World
from test_recycle import house, library  # noqa: F401  (fixtures)

KEY = "OL900L"


@pytest.fixture
def desk(library):  # noqa: F811
    app, session, _ = library
    world = World()
    app.extensions[service.EXTENSION_KEY] = [world]
    with app.app_context():
        yield session, world


def make_all(session, formats):
    made = wholeseries.confirm(session, SAM, KEY, formats)
    session.flush()
    return made


def drain(session):
    while queue.tick(session, SAM):
        session.flush()


def test_a_plan_says_what_would_be_wanted_and_what_is_skipped_and_wants_nothing(desk):
    session, _ = desk
    held = media_service.create_media(session, SAM, kind="book", title="Lantern Hill", authors=[ADA])
    session.add(Copy(media_id=held.id, format="epub", state="organized", added_at=datetime.now(timezone.utc)))
    media_service.create_media(session, SAM, kind="book", title="Lantern Rise", authors=[ADA], wanted=True)
    session.flush()

    plan = wholeseries.plan(session, SAM, KEY, ["audiobook", "book"])

    ebooks, audio = plan.parts
    assert [hit.title for hit in ebooks.to_get] == ["Lantern Fall"]
    assert [hit.title for hit in ebooks.held] == ["Lantern Hill"]
    assert [hit.title for hit in ebooks.wanted] == ["Lantern Rise"]
    assert [hit.title for hit in audio.to_get] == ["Lantern Hill", "Lantern Rise", "Lantern Fall"]
    assert session.scalars(select(WantList)).all() == [] and not plan.nothing


def test_confirming_makes_a_list_per_format_and_the_queue_wants_each_book_in_order_on_the_same_works(desk):
    session, _ = desk

    made = make_all(session, ["book", "audiobook"])

    assert [(part.kind, len(part.to_get)) for part, _ in made] == [("book", 3), ("audiobook", 3)]
    lists = session.scalars(select(WantList).order_by(WantList.id)).all()
    assert [(item.kind, item.source, item.state, item.name) for item in lists] == [
        ("book", "series", "confirmed", "The Lantern Wars (ebooks)"),
        ("audiobook", "series", "confirmed", "The Lantern Wars (audiobooks)")]
    assert session.scalars(select(Media)).all() == []  # nothing is wanted until the queue's turn
    assert queue.tick(session, SAM) == 5  # five a round
    drain(session)
    books = session.scalars(select(Media).order_by(Media.id)).all()
    assert len(books) == 6 and all(item.wanted for item in books)
    assert [item.title for item in books if item.kind == "book"] == ["Lantern Hill", "Lantern Rise", "Lantern Fall"]
    assert {(item.title, item.work) for item in books if item.kind == "audiobook"} == {
        ("Lantern Hill", "openlibrary:OL1W"), ("Lantern Rise", "openlibrary:OL2W"),
        ("Lantern Fall", "openlibrary:OL3W")}
    assert len({entry.series_id for item in books for entry in item.series_memberships}) == 1
    kinds = session.scalars(select(SeriesWant.kind).order_by(SeriesWant.kind)).all()
    assert kinds == ["audiobook", "book"]
    assert wholeseries.wanted_kinds(session, session.scalar(select(SeriesWant.series_id))) == ["audiobook", "book"]


def test_a_second_get_all_adds_only_what_is_not_wanted_and_the_series_is_recorded_once(desk):
    from libraryassembler.library import fields

    session, _ = desk
    make_all(session, ["book"])
    drain(session)
    rise = session.scalar(select(Media).where(Media.title == "Lantern Rise"))
    fields.edit(session, SAM, rise.id, {"wanted": False})  # one was stopped by hand: the only one left to get
    session.flush()

    again = make_all(session, ["book"])
    drain(session)

    assert [[hit.title for hit in part.to_get] for part, _ in again] == [["Lantern Rise"]]
    assert sorted(item.title for item in session.scalars(select(Media))) == [
        "Lantern Fall", "Lantern Hill", "Lantern Rise"]
    assert all(item.wanted for item in session.scalars(select(Media)))
    assert len(session.scalars(select(SeriesWant)).all()) == 1
    with pytest.raises(Refusal) as nothing:
        make_all(session, ["book"])
    assert nothing.value.code == "series_nothing_to_get"


def test_a_series_nobody_lists_is_refused_and_an_unknown_format_is(desk):
    session, world = desk
    world.series = []

    with pytest.raises(Refusal) as refusal:
        wholeseries.plan(session, SAM, "OL1L", ["book"])
    assert refusal.value.code == "series_not_listed"
    world.series = World().series
    with pytest.raises(Refusal) as formats:
        wholeseries.plan(session, SAM, KEY, ["tape"])
    assert formats.value.code == "media_kind_invalid"


# --- pages and the API ------------------------------------------------------------------------------------------------


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def web(house, library):  # noqa: F811
    app, session, _ = library
    _, clients, tmp, writer, reader = house
    app.extensions[service.EXTENSION_KEY] = [World()]
    return app, clients["Sam"], writer, reader


def test_the_results_offer_get_all_and_the_confirmation_lists_what_will_be_wanted(web, csrf_token):
    app, sam, _, _ = web

    results = text(sam.get("/add?q=lantern"))
    page = text(sam.get(f"/add/series/{KEY}?formats=book,audiobook&back=/add%3Fq%3Dlantern"))

    assert "Get all 3" in results and f"/add/series/{KEY}" in results
    assert "Get all of The Lantern Wars" in page and "As ebooks" in page and "As audiobooks" in page
    assert "3 will be wanted, in reading order" in page and "Want these 6 books" in page
    raw = sam.get(f"/add/series/{KEY}?formats=book").get_data(as_text=True)
    assert "<ol" not in raw  # no numbering of the list's own; the place in the series is the only number
    assert '<span class="place">1</span>' in raw and '<span class="place">2</span>' in raw
    done = sam.post(f"/add/series/{KEY}/get", data={
        "csrf_token": csrf_token(sam, "/add"), "formats": "book,audiobook", "back": "/add?q=lantern"})
    after = text(sam.get(done.headers["Location"]))
    assert done.headers["Location"].startswith("/add?q=lantern") and "Getting all of the series" in after
    assert "3 ebooks to get (0 held, 0 already wanted)" in after and "3 audiobooks to get" in after


def test_a_back_address_off_the_site_is_ignored_and_an_unlisted_series_says_so(web, csrf_token):
    app, sam, _, _ = web

    gone = sam.post(f"/add/series/{KEY}/get", data={
        "csrf_token": csrf_token(sam, "/add"), "formats": "", "back": "//evil.example"})
    unlisted = sam.get("/add/series/OL1L?formats=book")

    assert gone.headers["Location"].startswith("/add") and not gone.headers["Location"].startswith("//")
    assert "no list of the books" in text(sam.get(unlisted.headers["Location"]))


def test_the_series_page_says_what_is_wanted_and_offers_the_rest(web, csrf_token):
    app, sam, _, _ = web
    sam.post(f"/add/series/{KEY}/get", data={"csrf_token": csrf_token(sam, "/add"), "formats": "book",
                                             "back": "/add"})
    from libraryassembler.database import get_session_factory

    with app.app_context():
        session = get_session_factory(app)()
        drain(session)
        session.commit()
        series_id = session.scalar(select(SeriesWant.series_id))

    page = text(sam.get(f"/series/{series_id}"))

    assert "The whole series is wanted as ebooks." in page and "Get the rest" in page
    assert f"/add/series/{KEY}" in page and "Lantern Hill" in page


def test_the_api_gets_a_whole_series_with_a_read_write_key_only(web):
    app, _, writer, reader = web

    def call(key):
        return app.test_client().post(f"/api/v1/series/{KEY}/get", json={"formats": ["book", "audiobook"]},
                                      headers={"Authorization": f"Bearer {key}"})

    assert call(reader).status_code == 403
    made = call(writer)
    again = call(writer)

    assert made.status_code == 200
    body = made.get_json()
    assert body["name"] == "The Lantern Wars" and body["series_key"] == KEY
    parts = [(part["kind"], part["queued"], part["held"], part["want_list_id"] is not None) for part in body["parts"]]
    assert parts == [("book", 3, 0, True), ("audiobook", 3, 0, True)]
    assert again.status_code == 200  # the queue has not run, so nothing is wanted yet and a second ask is the same
    refused = app.test_client().post("/api/v1/series/OL1L/get", json={"formats": ["book"]},
                                     headers={"Authorization": f"Bearer {writer}"})
    assert refused.status_code == 404 and refused.get_json()["reason"] == "series_not_listed"


# --- want and follow together --------------------------------------------------------------------------------


def test_get_all_can_follow_the_series_in_the_same_step_and_the_want_is_kept_either_way(desk):
    from libraryassembler.follows import service as follows
    from libraryassembler.follows.models import Follow

    session, world = desk

    done = follows.get_and_follow(session, SAM, KEY, ["book"], follow=True)
    session.flush()

    assert [len(part.to_get) for part, _ in done.parts] == [3] and done.follow_note is None
    assert done.followed is not None and done.followed.name == "The Lantern Wars" and done.followed.formats == ["book"]
    assert done.followed.mode == "automatic" and session.scalars(select(SeriesWant)).one().kind == "book"
    assert "Following “The Lantern Wars”" in done.say() and "Getting all of the series" in done.say()

    again = follows.get_and_follow(session, SAM, KEY, ["audiobook"], follow=True)  # already followed: said, not refused
    assert again.followed is None and "Lantern Wars" in again.follow_note
    assert len(session.scalars(select(Follow)).all()) == 1 and len(session.scalars(select(SeriesWant)).all()) == 2


def test_a_provider_that_will_not_answer_does_not_undo_the_want(desk):
    from libraryassembler.follows import service as follows
    from libraryassembler.follows.models import Follow

    session, world = desk
    done = follows.get_and_follow(session, SAM, KEY, ["book"], follow=False)
    assert done.followed is None and done.follow_note is None and session.scalars(select(Follow)).all() == []
    world.down_series = True
    only = follows.follow_only(session, SAM, "OL901L", ["book"])  # a series not listed before, so not cached
    assert only.followed is None and only.follow_note and only.parts == []  # said, not raised
    assert len(session.scalars(select(SeriesWant)).all()) == 1


def test_the_confirmation_has_a_follow_box_that_is_off_and_ticking_it_follows(web, csrf_token):
    app, sam, _, _ = web
    raw = sam.get(f"/add/series/{KEY}?formats=book").get_data(as_text=True)
    assert 'name="follow"' in raw and "checked" not in raw.split('name="follow"')[1].split(">")[0]

    plain = sam.post(f"/add/series/{KEY}/get", data={"csrf_token": csrf_token(sam, "/add"), "formats": "book",
                                                     "back": "/add?q=lantern"})
    assert "Following" not in text(sam.get(plain.headers["Location"]))
    both = sam.post(f"/add/series/{KEY}/get", data={"csrf_token": csrf_token(sam, "/add"), "formats": "audiobook",
                                                    "follow": "1", "back": "/add?q=lantern"})
    said = text(sam.get(both.headers["Location"]))
    assert "Getting all of the series" in said and "Following “The Lantern Wars”" in said
    assert "The Lantern Wars" in text(sam.get("/follows"))


def test_a_series_with_nothing_left_to_get_can_still_be_followed_from_its_page(web, library, csrf_token):  # noqa: F811
    app, sam, _, _ = web
    sam.post(f"/add/series/{KEY}/get", data={"csrf_token": csrf_token(sam, "/add"), "formats": "book",
                                             "back": "/add"})
    with app.app_context():
        drain(library[1])  # the queue makes each wanted book; only then is nothing left to get
        library[1].commit()
    page = text(sam.get(f"/add/series/{KEY}?formats=book"))
    assert "nothing left to get" in page and f"/add/series/{KEY}/follow" in page
    done = sam.post(f"/add/series/{KEY}/follow", data={"csrf_token": csrf_token(sam, "/add"), "formats": "book",
                                                       "back": "/add"})
    assert "Following “The Lantern Wars”" in text(sam.get(done.headers["Location"]))


def test_the_list_on_the_page_has_one_row_per_book_with_the_place_in_its_own_cell(web):
    app, sam, _, _ = web
    raw = sam.get(f"/add/series/{KEY}?formats=book").get_data(as_text=True)
    assert raw.count('<li><span class="place">') == 3 and raw.count('<span class="what">') == 3
