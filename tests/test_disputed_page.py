"""Disputed fields and why a value won, on the media page and in the API (#181, ADR 0008)."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone

import pytest
from libraryassembler.database import session_scope
from libraryassembler.ingestion import identify
from libraryassembler.ingestion.models import Arrival, Item
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy
from libraryassembler.metadata import cache
from libraryassembler.metadata.providers import Record
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.truth import chooser, nightly

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
ISBN, ASIN = "9780441172719", "B000SEIBB8"


@pytest.fixture
def house(ready_app, add_member, sign_in):
    app = ready_app
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return app, browsers


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


def made(app, title="Dune", *, file_title=None, claims=(), filed=False):
    """A media the library made (nobody typed its title), with what a file and the providers said, and chosen."""
    with app.app_context(), session_scope(app) as session:
        media = media_service.create_media(
            session, identify.library_acting(Through.BACKGROUND), kind="book", title=title,
            identifier_pairs=[("isbn", ISBN), ("asin", ASIN)])
        if file_title:
            arrival = Arrival(kind="book", source="upload", origin="/tmp/x", created_at=NOW)
            session.add(arrival)
            session.flush()
            session.add(Item(arrival_id=arrival.id, kind="book", state="organized", label="x", format="epub",
                             evidence={"source": "epub", "title": file_title, "authors": ["Frank Herbert"]},
                             media_id=media.id, created_at=NOW, updated_at=NOW))
        for provider, key, record in claims:
            cache.put(session, provider, key, [Record(provider=provider, **record)])
        if filed:
            session.add(Copy(media_id=media.id, format="epub", folder="Herbert/Dune", state="organized",
                             added_at=NOW))
        session.flush()
        chooser.choose_media(session, media.id)
        return media.id


def tie(app):
    return made(app, file_title="Dune", claims=[("Audnexus", f"asin:{ASIN}", {"title": "Dune Messiah"})])


def test_a_disputed_title_shows_the_alternative_with_its_source_and_why_the_value_stands(house):
    app, browsers = house
    media_id = tie(app)

    page = text(browsers["Sam"].get(f"/media/{media_id}"))

    assert "Disputed." in page and "Audnexus said “Dune Messiah”" in page
    assert "Chosen from Embedded file metadata. Audnexus said “Dune Messiah” instead." in page
    assert "Use “Dune Messiah” instead" in page and 'name="csrf_token"' in page
    assert f"/media/{media_id}/fields/title/use" in page


def test_using_the_alternative_is_the_members_own_edit_that_a_run_leaves_alone_and_undo_takes_back(house, csrf_token):
    app, browsers = house
    media_id = tie(app)
    sam = browsers["Sam"]

    done = sam.post(f"/media/{media_id}/fields/title/use",
                    data={"csrf_token": csrf_token(sam, f"/media/{media_id}"), "value": "Dune Messiah"})

    assert done.status_code == 303
    page = text(sam.get(f"/media/{media_id}"))
    assert "<h1>Dune Messiah</h1>" in page and "by Sam" in page and "Disputed." not in page
    with app.app_context(), session_scope(app) as session:
        nightly.run(session, now=NOW)
        assert media_service.get(session, media_id).title == "Dune Messiah"
    revert = sam.post(f"/media/{media_id}/fields/title/revert",
                      data={"csrf_token": csrf_token(sam, f"/media/{media_id}")})
    assert revert.status_code == 303 and "<h1>Dune</h1>" in text(sam.get(f"/media/{media_id}"))


def test_a_field_with_one_source_says_where_it_came_from_and_is_not_disputed(house):
    app, browsers = house
    media_id = made(app, title="x", claims=[("Open Library", f"isbn:{ISBN}", {"title": "Dune"})])

    page = text(browsers["Sam"].get(f"/media/{media_id}"))

    assert "Chosen from Open Library; no other source disagrees." in page and "Disputed" not in page


def test_the_fields_with_no_column_are_listed_as_also_reported(house):
    app, browsers = house
    media_id = made(app, claims=[("Open Library", f"isbn:{ISBN}", {
        "title": "Dune", "publisher": "Ace", "year": 1990, "narrators": ["Scott Brick"], "runtime_seconds": 7200})])

    page = text(browsers["Sam"].get(f"/media/{media_id}"))

    assert "Also reported" in page
    for expected in ("Publisher", "Ace", "Published", "1990", "Narrators", "Scott Brick", "Length", "2:00 h"):
        assert expected in page


def test_a_winner_that_waits_on_filed_copies_says_so_and_can_be_taken_by_hand(house, csrf_token):
    app, browsers = house
    media_id = made(app, title="Wrong Name", filed=True,
                    claims=[("Open Library", f"isbn:{ISBN}", {"title": "Dune"})])
    sam = browsers["Sam"]

    page = text(sam.get(f"/media/{media_id}"))

    assert "<h1>Wrong Name</h1>" in page and "A different title is waiting." in page
    assert "Open Library prefers “Dune”" in page and "filed under the current name" in page
    sam.post(f"/media/{media_id}/fields/title/use",
             data={"csrf_token": csrf_token(sam, f"/media/{media_id}"), "value": "Dune"})
    assert "<h1>Dune</h1>" in text(sam.get(f"/media/{media_id}"))


def test_a_field_that_is_not_a_column_cannot_be_set_from_the_page(house, csrf_token):
    app, browsers = house
    media_id = tie(app)
    sam = browsers["Sam"]

    done = sam.post(f"/media/{media_id}/fields/narrators/use",
                    data={"csrf_token": csrf_token(sam, f"/media/{media_id}"), "value": "x"}, follow_redirects=True)

    assert "narrators" in text(done) and "<h1>Dune</h1>" in text(done)


# --- the API ----------------------------------------------------------------------------------------------------


def test_the_media_endpoint_carries_what_was_chosen_the_runner_up_and_the_support(house):
    app, browsers = house
    media_id = tie(app)
    sam = browsers["Sam"]
    token = re.search(r'name="csrf_token" value="([^"]+)"', sam.get("/account").get_data(as_text=True)).group(1)
    sam.post("/account/keys", data={"csrf_token": token, "label": "ro", "scope": "read_only", "expiry": "never"})
    key = re.findall(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}", sam.get("/account").get_data(as_text=True))[-1]

    body = app.test_client().get(f"/api/v1/media/{media_id}", headers={"Authorization": f"Bearer {key}"}).get_json()

    title = next(item for item in body["chosen"] if item["field"] == "title")
    assert title["value"] == "Dune" and title["sources"] == ["Embedded file metadata"] and title["disputed"] is True
    assert title["runner_up"] == {"value": "Dune Messiah", "sources": ["Audnexus"]} and title["waiting"] is None
    assert title["supported_by"][0].startswith("item:")
    listed = app.test_client().get("/api/v1/media", headers={"Authorization": f"Bearer {key}"}).get_json()
    assert listed["items"][0]["chosen"] is None
