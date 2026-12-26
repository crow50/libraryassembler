"""The want list pages and API: make a list, follow its matching, confirm it, resolve the rest (#218, spec 4.7)."""
from __future__ import annotations

import html
import io
import re
from datetime import datetime, timezone

import pytest
from libraryassembler import workers
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import dropfolder
from libraryassembler.library.models import Media
from libraryassembler.metadata import service as metadata
from sqlalchemy import select

from test_recycle import house, library  # noqa: F401,F811  (fixtures: the household, signed in, with keys)
from test_wantlist_match import DUNE, DUNE_MESSIAH, DUNE_TWO, KINGS, WORDS, Fake, FakeAudio

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
LINES = ("The Way of Kings - Brandon Sanderson\nDune - Frank Herbert\nNonexistent Book - Nobody Zed\n"
         "9780765326350\nWords of Radiance by Brandon Sanderson")


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def home(house):  # noqa: F811
    app, clients, tmp, writer, reader = house
    app.extensions[metadata.EXTENSION_KEY] = [Fake(KINGS, WORDS, DUNE, DUNE_TWO, DUNE_MESSIAH), FakeAudio()]
    session = get_session_factory(app)()

    class Home:
        pass

    h = Home()
    h.app, h.clients, h.writer, h.reader, h.session = app, clients, writer, reader, session
    h.watcher = dropfolder.Watcher()
    yield h
    session.rollback()
    session.close()


def rounds(h, count=3):
    for step in range(count):
        workers.tick(h.app, h.watcher, step * 31, wall=NOW)


def post(client, csrf_token, path, referer="/wantlists", **data):
    response = client.post(path, data={"csrf_token": csrf_token(client, referer), **data})
    assert response.status_code == 303, response.get_data(as_text=True)[:300]
    return text(client.get(response.headers["Location"]))


# --- the pages -----------------------------------------------------------------------------------------------


def test_a_list_is_pasted_followed_through_its_buckets_confirmed_and_wanted(home, csrf_token):
    sam = home.clients["Sam"]
    assert "Make a want list" in text(sam.get("/wantlists/new"))

    page = post(sam, csrf_token, "/wantlists/new", referer="/wantlists/new", kind="book", text=LINES, name="Winter")

    assert "Made “Winter”" in page and "Winter" in page and "Looking at the list" in page
    assert "hx-get" in page and "every 5s [document.visibilityState" in page
    rounds(home)
    page = text(sam.get("/wantlists/1"))
    for label in ("Matched: 2", "Ambiguous: 1", "Unmatched: 1", "Unparseable: 1"):
        assert label in page, label
    assert "Looking at the list" not in page and "hx-get" not in page.split("<ul class=\"buckets\">")[0]
    assert "<code>9780765326350</code>" in page and "not a valid ISBN" in page
    assert "Confirm: want the 2 matched" in page and "Leave it out" in page and "Add anyway" in page

    said = post(sam, csrf_token, "/wantlists/1/confirm", referer="/wantlists/1")
    assert "Confirmed: 2 queued" in said and "2 still waiting their turn" in said
    assert home.session.scalars(select(Media)).all() == []  # not before the queue's round
    rounds(home, 1)
    titles = [m.title for m in home.session.scalars(select(Media).order_by(Media.id))]
    assert titles == ["The Way of Kings", "Words of Radiance"]
    assert all(m.wanted for m in home.session.scalars(select(Media)))
    assert "Wanted" in text(sam.get("/wanted")) and "The Way of Kings" in text(sam.get("/wanted"))


def test_the_ambiguous_one_is_resolved_from_the_page_with_this_one_and_joins_a_second_confirmation(home, csrf_token):
    sam = home.clients["Sam"]
    post(sam, csrf_token, "/wantlists/new", referer="/wantlists/new", kind="book", text=LINES)
    rounds(home)
    post(sam, csrf_token, "/wantlists/1/confirm", referer="/wantlists/1")
    rounds(home, 1)
    page = text(sam.get("/wantlists/1?bucket=ambiguous"))
    assert page.count("This one") == 2
    assert "Dune by Frank Herbert" in page and "Dune by Frank Herbert, Brian Herbert" in page
    entry = re.search(r'id="entry-(\d+)" class="bucket-ambiguous', page).group(1)

    said = post(sam, csrf_token, f"/wantlists/1/entries/{entry}/choose", referer="/wantlists/1", index="1")
    assert "That one is matched now" in said and "Confirm: want the 1 matched" in said
    post(sam, csrf_token, "/wantlists/1/confirm", referer="/wantlists/1")
    rounds(home, 1)

    assert "Dune" in [m.title for m in home.session.scalars(select(Media))]


def test_add_anyway_correct_the_line_and_leave_it_out_from_the_page(home, csrf_token):
    sam = home.clients["Sam"]
    post(sam, csrf_token, "/wantlists/new", referer="/wantlists/new", kind="book", text=LINES)
    rounds(home)
    page = text(sam.get("/wantlists/1"))
    ids = {bucket: re.search(rf'id="entry-(\d+)" class="bucket-{bucket}', page).group(1)
           for bucket in ("unmatched", "unparseable")}

    assert "Added and wanted" in post(sam, csrf_token, f"/wantlists/1/entries/{ids['unmatched']}/add-anyway",
                                      referer="/wantlists/1")
    assert "Reading it again" in post(sam, csrf_token, f"/wantlists/1/entries/{ids['unparseable']}/rematch",
                                      referer="/wantlists/1", text="9780765326355")
    rounds(home, 1)
    page = text(sam.get("/wantlists/1"))
    assert "Matched: 3" in page and "Unparseable" not in page.split('<ul class="buckets">')[1].split("</ul>")[0]
    left = post(sam, csrf_token, f"/wantlists/1/entries/{ids['unparseable']}/discard", referer="/wantlists/1")
    assert "Left out." in left
    unverified = home.session.scalars(select(Media).where(Media.title == "Nonexistent Book")).one()
    assert unverified.wanted and unverified.unverified


def test_a_refused_action_says_why_and_a_whole_list_can_be_discarded(home, csrf_token):
    sam = home.clients["Sam"]
    post(sam, csrf_token, "/wantlists/new", referer="/wantlists/new", kind="book", text="Nonexistent Book - Nobody Zed")

    early = post(sam, csrf_token, "/wantlists/1/confirm", referer="/wantlists/1")
    assert "has not looked at 1 of the entries yet" in early
    rounds(home)
    assert "Nothing in “" in post(sam, csrf_token, "/wantlists/1/confirm", referer="/wantlists/1")
    assert "Discarded" in post(sam, csrf_token, "/wantlists/1/discard", referer="/wantlists/1")
    assert "discarded" in text(sam.get("/wantlists")) and "Confirm:" not in text(sam.get("/wantlists/1"))
    assert "There is no want list 9" in text(sam.get(sam.get("/wantlists/9").headers["Location"]))


def test_a_csv_is_read_mapped_by_the_person_and_made_into_a_list(home, csrf_token):
    sam = home.clients["Sam"]
    data = {"csrf_token": csrf_token(sam, "/wantlists/new"), "kind": "book", "name": "",
            "file": (io.BytesIO(b"Name of work,Who wrote it\nDune,Frank Herbert\nThe Way of Kings,Brandon Sanderson\n"),
                     "books.csv")}

    mapping = text(sam.post("/wantlists/new", data=data, content_type="multipart/form-data"))

    assert "Which column is which?" in mapping and "2 rows found" in mapping and "Name of work" in mapping
    csv_text = html.unescape(re.search(r'<textarea name="csv" hidden>(.*?)</textarea>', mapping, re.S).group(1))
    said = post(sam, csrf_token, "/wantlists/new/csv", referer="/wantlists/new", kind="book", name="From a file",
                csv=csv_text, role=["title", "author"])
    assert "Made “From a file”" in said
    rounds(home)
    page = text(sam.get("/wantlists/1"))
    assert "Matched: 1" in page and "Ambiguous: 1" in page  # Dune has two editions, The Way of Kings one
    bad = post(sam, csrf_token, "/wantlists/new/csv", referer="/wantlists/new", kind="book", csv=csv_text,
               role=["ignore", "ignore"])
    assert "needs a column for the title, ISBN, ASIN or URL" in bad


def test_an_empty_paste_is_refused_on_the_form_with_what_was_typed_kept(home, csrf_token):
    sam = home.clients["Sam"]

    response = sam.post("/wantlists/new", data={"csrf_token": csrf_token(sam, "/wantlists/new"), "kind": "book",
                                                "text": "   ", "name": "Keep me"})

    assert response.status_code == 400 and "paste at least one line" in text(response) and "Keep me" in text(response)


def test_the_lists_page_and_the_links_to_it(home, csrf_token):
    sam = home.clients["Sam"]
    assert "No list yet" in text(sam.get("/wantlists"))
    post(sam, csrf_token, "/wantlists/new", referer="/wantlists/new", kind="audiobook", text="B003P2WO5E", name="Audio")

    page = text(sam.get("/wantlists"))

    assert "Audio" in page and "audiobooks, 1 line" in page
    assert "/wantlists" in text(sam.get("/wanted")) and "paste a want list" in text(sam.get("/add"))
    assert sam.get("/wantlists/1/progress").status_code == 200
    assert home.app.test_client().get("/wantlists").status_code in (302, 303, 401)


# --- the API -----------------------------------------------------------------------------------------------


def call(home, key, method, path, **kwargs):
    return getattr(home.app.test_client(), method)(f"/api/v1{path}", headers={"Authorization": f"Bearer {key}"},
                                                   **kwargs)


def test_the_api_makes_a_list_answers_accepted_and_follows_it_to_review(home):
    made = call(home, home.writer, "post", "/wantlists", json={"kind": "book", "text": LINES, "name": "API list"})

    assert made.status_code == 202
    body = made.get_json()
    assert (body["state"], body["total"], body["looked_at"]) == ("matching", 5, 1)  # the unreadable line counts
    assert (body["counts"]["pending"], body["counts"]["unparseable"]) == (4, 1)
    assert call(home, home.reader, "post", "/wantlists", json={"kind": "book", "text": LINES}).status_code == 403
    rounds(home)
    done = call(home, home.reader, "get", "/wantlists/1").get_json()
    assert (done["state"], done["looked_at"], done["confirmable"], done["open"]) == ("review", 5, 2, 5)
    assert done["counts"] == {"pending": 0, "matched": 2, "held": 0, "wanted": 0, "ambiguous": 1, "unmatched": 1,
                              "unverifiable": 0, "unparseable": 1}


def test_the_api_lists_entries_by_bucket_with_candidates_and_reasons(home):
    call(home, home.writer, "post", "/wantlists", json={"kind": "book", "text": LINES})
    rounds(home)

    page = call(home, home.reader, "get", "/wantlists/1/entries?bucket=ambiguous").get_json()
    bad = call(home, home.reader, "get", "/wantlists/1/entries?bucket=unparseable").get_json()["items"][0]
    everything = call(home, home.reader, "get", "/wantlists/1/entries?limit=2").get_json()

    entry = page["items"][0]
    assert (entry["title"], entry["authors"]) == ("Dune", ["Frank Herbert"])
    assert (entry["bucket"], entry["state"]) == ("ambiguous", "open")
    assert [c["isbn"] for c in entry["candidates"]] == ["9780441172719", "9780593099322"]
    assert bad["raw"] == "9780765326350" and "not a valid ISBN" in bad["reason"]
    assert len(everything["items"]) == 2 and everything["next_cursor"]
    assert call(home, home.reader, "get", "/wantlists/9").status_code == 404


def test_the_api_confirms_resolves_and_refuses_what_changed(home):
    call(home, home.writer, "post", "/wantlists", json={"kind": "book", "text": LINES})
    early = call(home, home.writer, "post", "/wantlists/1/confirm")
    assert (early.status_code, early.get_json()["reason"]) == (409, "wantlist_still_matching")
    rounds(home)
    entries = {item["bucket"]: item["id"] for item in
               call(home, home.reader, "get", "/wantlists/1/entries").get_json()["items"]}

    assert call(home, home.reader, "post", "/wantlists/1/confirm").status_code == 403
    confirmed = call(home, home.writer, "post", "/wantlists/1/confirm").get_json()
    assert (confirmed["queued"], confirmed["list"]["state"], confirmed["list"]["queued"]) == (2, "confirmed", 2)
    chose = call(home, home.writer, "post", f"/wantlists/1/entries/{entries['ambiguous']}/choose", json={"index": 0})
    assert chose.get_json()["bucket"] == "matched"
    too_far = call(home, home.writer, "post", f"/wantlists/1/entries/{entries['unmatched']}/choose", json={"index": 3})
    assert (too_far.status_code, too_far.get_json()["reason"]) == (400, "want_entry_no_candidate")
    anyway = call(home, home.writer, "post", f"/wantlists/1/entries/{entries['unmatched']}/add-anyway")
    assert anyway.get_json()["state"] == "done" and anyway.get_json()["media_id"]
    again = call(home, home.writer, "post", f"/wantlists/1/entries/{entries['unmatched']}/add-anyway")
    assert (again.status_code, again.get_json()["reason"]) == (409, "want_entry_not_open")
    rematched = call(home, home.writer, "post", f"/wantlists/1/entries/{entries['unparseable']}/rematch",
                     json={"text": "Words of Radiance - Brandon Sanderson"}).get_json()
    assert rematched["bucket"] == "pending" and rematched["title"] == "Words of Radiance"
    discarded = call(home, home.writer, "post", f"/wantlists/1/entries/{entries['unparseable']}/discard")
    assert discarded.get_json()["state"] == "discarded"
    rounds(home, 2)
    listed = call(home, home.reader, "get", "/wantlists").get_json()
    assert [(item["id"], item["state"]) for item in listed["items"]] == [(1, "confirmed")]
    gone = call(home, home.writer, "post", "/wantlists/1/discard").get_json()
    assert gone["state"] == "discarded"
    assert call(home, home.writer, "post", "/wantlists/1/discard").get_json()["reason"] == "wantlist_closed"


def test_the_api_takes_a_csv_and_says_what_is_wrong_with_it(home):
    csv_text = "Title,Author\nDune,Frank Herbert\n"

    made = call(home, home.writer, "post", "/wantlists", json={"kind": "book", "csv": csv_text})
    both = call(home, home.writer, "post", "/wantlists", json={"kind": "book", "csv": csv_text, "text": "x"})
    bad_roles = call(home, home.writer, "post", "/wantlists", json={"kind": "book", "csv": csv_text,
                                                                    "roles": ["ignore", "ignore"]})
    empty = call(home, home.writer, "post", "/wantlists", json={"kind": "book", "text": ""})

    assert made.status_code == 202 and made.get_json()["source"] == "csv"
    reasons = (both.status_code, bad_roles.get_json()["reason"], empty.get_json()["reason"])
    assert reasons == (400, "wantlist_csv_mapping", "wantlist_empty")


def test_the_want_list_endpoints_are_in_the_openapi_document(home):
    paths = home.app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert {"/api/v1/wantlists", "/api/v1/wantlists/{list_id}", "/api/v1/wantlists/{list_id}/entries",
            "/api/v1/wantlists/{list_id}/confirm", "/api/v1/wantlists/{list_id}/discard",
            "/api/v1/wantlists/{list_id}/entries/{entry_id}/choose",
            "/api/v1/wantlists/{list_id}/entries/{entry_id}/add-anyway",
            "/api/v1/wantlists/{list_id}/entries/{entry_id}/discard",
            "/api/v1/wantlists/{list_id}/entries/{entry_id}/rematch"} <= set(paths)
