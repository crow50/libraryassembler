# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""The review queue (#262, spec section 5): items the library would not guess, each with its evidence judged against the
file, decided by a person. No candidate is preselected, every action checks the item's current state, a decision shows
an undo line, and the pages, the API and MCP all do the same."""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.ingestion import review
from libraryassembler.ingestion.models import Item
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Media
from libraryassembler.metadata import service as metadata
from libraryassembler.metadata.providers import Record
from libraryassembler.refusal import Refusal
from sqlalchemy import select

from test_identification import epub
from test_placement import ADMIN, SAM, arrive
from test_recycle import library

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")
DUNE = Record(provider="Fake Library", title="Dune", authors=["Frank Herbert"], year=1965, publisher="Ace",
              identifiers=[("openlibrary", "OL893415W"), ("isbn", "9780441172719")])
AUDIO_DUNE = Record(provider="Fake Audible", title="Dune", authors=["Frank Herbert"], narrators=["Scott Brick"],
                    runtime_seconds=76_000, identifiers=[("asin", "B002V0QK4C")])


class Fake:
    name, setting, takes = "Fake Library", "open_library_enabled", frozenset({"isbn", "asin", "search"})

    def __init__(self, *records):
        self.records, self.down = list(records), False

    def lookup_isbn(self, isbn):
        return None

    def lookup_asin(self, asin):
        return None

    def search(self, title, authors=""):
        from libraryassembler.metadata.providers import ProviderUnavailable

        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return [record for record in self.records if title.casefold() in record.title.casefold()]

    def works(self, text):
        return self.search(text)


@pytest.fixture(autouse=True)
def in_the_app(request, library):
    """The services ask the providers through the current application, as they do inside a request. A test that
    drives the pages or the API through a browser has requests of its own and needs no context left open."""
    if "signed_in" in request.fixturenames:
        yield
        return
    with library[0].app_context():
        yield


def waiting_item(library, provider=None, name="dune.epub", title="Dune"):
    """An EPUB that says a title and no author: weak evidence, so it waits in review."""
    app, session, tmp = library
    app.extensions[metadata.EXTENSION_KEY] = [provider or Fake(DUNE)]
    arrival = arrive(session, "book", {name: epub(title, ())}, place=False)
    item = arrival.items[0]
    assert item.state == "in_review" and item.reason_code == "review_weak_evidence"
    session.flush()
    return app, session, tmp, item


# --- the evidence ---------------------------------------------------------------------------------------------------


def test_the_queue_lists_what_waits_and_a_candidate_is_judged_against_the_file_never_preselected(library):
    app, session, tmp, item = waiting_item(library)

    rail = review.waiting(session)
    shown = review.view(session, ADMIN, item.id)

    assert [one.id for one in rail.items] == [item.id] and rail.total == 1
    assert rail.reasons == [("review_weak_evidence", 1)]
    assert shown.open and shown.reason and "enough" in shown.reason or shown.reason
    assert [candidate.title for candidate in shown.candidates] == ["Dune"]
    cells = {cell.field: cell for cell in shown.candidates[0].cells}
    assert (cells["title"].judged, cells["authors"].judged, cells["year"].judged) == ("agrees", "silent", "silent")
    assert (shown.candidates[0].matches, shown.candidates[0].total) == (1, 1)
    assert review.view(session, ADMIN, item.id).item.state == "in_review"  # looking changes nothing


def test_judging_is_against_the_file_and_the_file_saying_nothing_is_not_a_difference():
    assert review.judge("authors", ["frank herbert"], ["Frank Herbert"]) == "agrees"
    assert review.judge("authors", ["Frank Herbert"], ["Brian Herbert"]) == "differs"
    assert review.judge("authors", [], ["Frank Herbert"]) == "silent"
    assert review.judge("duration", 76_000, 76_900) == "agrees" and review.judge("duration", 76_000, 40_000) == "differs"
    assert review.judge("title", "The Way of Kings", "Way of Kings") == "agrees"
    assert review.judge("year", 1965, None) == "differs" and review.judge("year", None, 1965) == "silent"
    assert review.judge("identifier", ["9780441172719"], ["9780441172719", "B002V0QK4C"]) == "agrees"


def test_a_candidate_that_looks_like_the_wrong_kind_carries_a_warning(library):
    app, session, tmp, item = waiting_item(library, Fake(AUDIO_DUNE))

    candidate = review.view(session, ADMIN, item.id).candidates[0]

    assert candidate.warning and "audiobook" in candidate.warning


def test_a_service_that_is_down_is_a_note_not_an_error(library):
    provider = Fake(DUNE)
    provider.down = True
    app, session, tmp, item = waiting_item(library, provider)

    shown = review.view(session, ADMIN, item.id)

    assert shown.candidates == [] and shown.note


# --- deciding -------------------------------------------------------------------------------------------------------


def test_confirming_a_candidate_files_the_item_as_that_book_and_a_second_decision_is_refused(library):
    app, session, tmp, item = waiting_item(library)
    token = review.view(session, ADMIN, item.id).candidates[0].token

    done = review.confirm(session, SAM, item.id, token)

    assert done.state == "organized" and done.media_id
    media = session.get(Media, done.media_id)
    assert (media.title, media.author_names) == ("Dune", ["Frank Herbert"])
    assert (tmp / "books" / "Frank Herbert" / "Dune").is_dir()
    with pytest.raises(Refusal) as stale:
        review.confirm(session, SAM, item.id, token)  # Back, a second tab, a second member
    assert stale.value.code == "review_item_resolved" and "organized" in stale.value.detail
    assert review.waiting(session).total == 0


def test_a_token_that_is_not_a_candidate_is_refused_before_anything_changes(library):
    app, session, tmp, item = waiting_item(library)

    for token in ("", "not-base64!", "e30="):
        with pytest.raises(Refusal) as refused:
            review.confirm(session, SAM, item.id, token)
        assert refused.value.code == "review_candidate_invalid"
    assert session.get(Item, item.id).state == "in_review"


def test_picking_a_book_the_library_has_files_it_there_and_the_other_kind_is_refused(library):
    app, session, tmp, item = waiting_item(library)
    have = media_service.create_media(session, SAM, kind="book", title="Dune", authors=["Frank Herbert"])
    audio = media_service.create_media(session, SAM, kind="audiobook", title="Dune", authors=["Frank Herbert"])

    with pytest.raises(Refusal) as wrong:
        review.pick(session, SAM, item.id, audio.id)
    done = review.pick(session, SAM, item.id, have.id)

    assert wrong.value.code == "review_wrong_kind" and done.media_id == have.id and done.state == "organized"


def test_entering_the_book_by_hand_makes_it_and_files_the_item(library):
    app, session, tmp, item = waiting_item(library)

    done = review.enter(session, SAM, item.id, "Dune Messiah", "Frank Herbert")

    media = session.get(Media, done.media_id)
    assert (media.title, media.author_names, done.state) == ("Dune Messiah", ["Frank Herbert"], "organized")


def test_leaving_an_item_unidentified_keeps_its_files_where_they_arrived_and_can_be_taken_back(library):
    app, session, tmp, item = waiting_item(library)

    left = review.leave(session, SAM, item.id)

    assert left.state == "unidentified" and review.waiting(session).total == 0
    assert not (tmp / "books" / "Frank Herbert").exists()
    back = review.undo_decision(session, SAM, item.id)
    assert back.state == "in_review" and back.reason_code == "review_undone" and review.waiting(session).total == 1
    with pytest.raises(Refusal) as nothing:
        review.undo_decision(session, SAM, item.id)
    assert nothing.value.code == "review_nothing_to_undo"


def test_undoing_a_confirmed_item_takes_the_copy_back_out_and_it_waits_again(library):
    app, session, tmp, item = waiting_item(library)
    review.confirm(session, SAM, item.id, review.view(session, ADMIN, item.id).candidates[0].token)
    assert (tmp / "books" / "Frank Herbert" / "Dune").is_dir()

    back = review.undo_decision(session, SAM, item.id)

    assert back.state == "in_review" and not (tmp / "books" / "Frank Herbert" / "Dune").exists()


def test_the_next_open_item_follows_the_one_decided_and_the_window_is_bounded(library):
    app, session, tmp, first = waiting_item(library)
    second = arrive(session, "book", {"other.epub": epub("Dune Messiah", ())}, place=False).items[0]
    session.flush()

    assert review.next_open(session, first.id).id == second.id
    assert review.next_open(session, second.id).id == first.id  # wraps round to what is left
    assert review.waiting(session, reason="review_weak_evidence", limit=1).items[0].id == first.id
    assert review.waiting(session, reason="review_near_match").total == 0


# --- the pages ------------------------------------------------------------------------------------------------------


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def signed_in(library, add_member, sign_in, csrf_token):
    app, session, tmp = library
    with app.app_context():
        app, session, tmp, item = waiting_item(library)
        session.commit()
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    assert sign_in(browser, "Sam").status_code == 303

    def make_key(scope):
        browser.post("/account/keys", data={"csrf_token": csrf_token(browser, "/account"), "label": scope,
                                            "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    return app, session, tmp, item, browser, csrf_token, make_key("read_write"), make_key("read_only")


def test_the_page_shows_the_evidence_and_a_decision_ends_with_an_undo_line(signed_in):
    app, session, tmp, item, browser, token, writer, reader = signed_in

    assert 'href="/review"' in text(browser.get("/"))  # the menu entry shows
    start = browser.get("/review")
    assert start.status_code == 303 and start.headers["Location"].endswith(f"/review/{item.id}")
    page = text(browser.get(f"/review/{item.id}"))
    assert "What the file says" in page and "1 of 1 fields match the file." in page
    assert "confirm this record" in page and 'name="token"' in page
    assert 'name="block_release"' not in page  # no download behind it

    sent = browser.post(f"/review/{item.id}/confirm", data={
        "csrf_token": token(browser, f"/review/{item.id}"),
        "token": re.search(r'name="token" value="([^"]+)"', page).group(1)})
    assert sent.status_code == 303
    after = text(browser.get(sent.headers["Location"]))
    assert "Nothing is waiting for a decision." in after and "Undo" in after

    again = browser.post(f"/review/{item.id}/confirm", data={
        "csrf_token": token(browser, "/review"), "token": re.search(r'name="token" value="([^"]+)"', page).group(1)})
    assert "not waiting for a decision any more" in text(browser.get(again.headers["Location"]))

    undone = browser.post(f"/review/{item.id}/undo", data={"csrf_token": token(browser, "/review")})
    assert "waiting for a decision again" in text(browser.get(undone.headers["Location"]))


def test_the_activity_page_links_to_review(signed_in):
    app, session, tmp, item, browser, token, writer, reader = signed_in

    page = text(browser.get("/activity"))

    assert 'href="/review"' in page and "not built yet" not in page


# --- the API --------------------------------------------------------------------------------------------------------


def test_the_api_lists_shows_confirms_and_undoes_and_a_read_only_key_cannot_decide(signed_in):
    app, session, tmp, item, browser, token, writer, reader = signed_in
    client = app.test_client()

    def call(method, key, path, **kwargs):
        return getattr(client, method)(path, headers={"Authorization": f"Bearer {key}"}, **kwargs)

    listed = call("get", reader, "/api/v1/review").get_json()
    assert [row["id"] for row in listed["items"]] == [item.id] and listed["items"][0]["reason_code"]
    detail = call("get", reader, f"/api/v1/review/{item.id}").get_json()
    assert detail["open"] is True and len(detail["candidates"]) == 1
    candidate = detail["candidates"][0]
    assert candidate["matches"] == 1 and {cell["field"]: cell["judged"] for cell in candidate["cells"]}["title"] == "agrees"
    assert call("post", reader, f"/api/v1/review/{item.id}/confirm", json={"token": candidate["token"]}).status_code == 403
    assert call("post", writer, f"/api/v1/review/{item.id}/confirm", json={"token": "nope"}).get_json()[
        "reason"] == "review_candidate_invalid"

    done = call("post", writer, f"/api/v1/review/{item.id}/confirm", json={"token": candidate["token"]})
    assert done.status_code == 200 and done.get_json()["state"] == "organized"
    stale = call("post", writer, f"/api/v1/review/{item.id}/confirm", json={"token": candidate["token"]})
    assert stale.status_code == 409 and stale.get_json()["reason"] == "review_item_resolved"
    assert call("post", writer, f"/api/v1/review/{item.id}/undo").get_json()["state"] == "in_review"
    assert call("post", writer, f"/api/v1/review/{item.id}/leave", json={}).get_json()["state"] == "unidentified"
    assert call("get", reader, "/api/v1/review/999").status_code == 404
