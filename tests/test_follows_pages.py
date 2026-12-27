"""The Follows page, the Follow buttons and the follows API (#245): every action on a page and through a key, a
read-only key refused on writes, stale answers refused with a reason, no script, tokens on every form."""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.metadata import service as metadata

from test_follows import ADA, FALL, HILL, RISE, SAM, World, work  # noqa: F401
from test_recycle import house, library  # noqa: F401  (fixtures)


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def web(house, library):  # noqa: F811
    app, session, _ = library
    _, clients, tmp, writer, reader = house
    world = World()
    app.extensions[metadata.EXTENSION_KEY] = [world]
    return app, clients["Sam"], world, writer, reader, session


def post(client, csrf_token, path, referer="/follows", **data):
    response = client.post(path, data={"csrf_token": csrf_token(client, referer), **data})
    assert response.status_code == 303, response.get_data(as_text=True)[:300]
    return response, text(client.get(response.headers["Location"]))


def test_the_empty_pages_say_what_to_do(web):
    _, sam, *_ = web

    page = text(sam.get("/follows"))
    suggestions = text(sam.get("/follows?tab=suggestions"))

    assert "You follow nothing yet" in page and "Following (0)" in page and "Suggestions (0)" in page
    assert "No suggestions" in suggestions


def test_a_series_is_followed_from_a_result_and_the_follow_page_offers_the_back_catalogue(web, csrf_token):
    app, sam, world, *_ = web
    world.works = lambda text: [HILL]
    results = text(sam.get("/add?q=lantern"))

    assert "Follow “The Lantern Wars”" in results
    response, page = post(sam, csrf_token, "/follows/series", referer="/add", series_key="OL900L", formats="book",
                          back="/add?q=lantern")

    assert response.headers["Location"].startswith("/follows/1")
    assert "Following “The Lantern Wars”" in page and "wants new entries by itself" in page
    assert "2 entries on the list when you followed are neither held nor wanted" in page
    assert "As ebooks:" in page and "2 would be wanted" in page and "Want these 2" in page
    _, again = post(sam, csrf_token, "/follows/series", referer="/add", series_key="OL900L", back="/add?q=lantern")
    assert "already followed" in again


def test_backfill_one_confirmation_then_the_queue_and_a_second_says_nothing_is_left(web, csrf_token):
    app, sam, world, writer, reader, session = web
    post(sam, csrf_token, "/follows/series", referer="/add", series_key="OL900L", formats="book", back="/add")

    _, done = post(sam, csrf_token, "/follows/1/backfill", referer="/follows/1")
    _, repeat = post(sam, csrf_token, "/follows/1/backfill", referer="/follows/1")

    assert "Getting the back catalogue: 2 ebooks" in done and "five at a time" in done
    assert "Nothing is left of the back catalogue to get" in text(sam.get("/follows/1")) or "nothing to add" in repeat


def test_check_now_pause_resume_and_unfollow(web, csrf_token):
    app, sam, world, *_ = web
    post(sam, csrf_token, "/follows/series", referer="/add", series_key="OL900L", formats="book", back="/add")
    world.series = [HILL, RISE, FALL]

    _, checked = post(sam, csrf_token, "/follows/1/sync", referer="/follows", back="/follows")
    _, paused = post(sam, csrf_token, "/follows/1/pause", on="1")
    _, resumed = post(sam, csrf_token, "/follows/1/pause", on="0")
    _, saved = post(sam, csrf_token, "/follows/1/update", referer="/follows/1", mode="suggest",
                    formats="book,audiobook")
    world.down = True
    _, down = post(sam, csrf_token, "/follows/1/sync", back="/follows")
    _, gone = post(sam, csrf_token, "/follows/1/unfollow")

    assert "Checked: 1 new, 1 wanted" in checked and "Paused" in paused and "Resumed" in resumed and "Saved" in saved
    assert "Can't sync" in down and "No longer following “The Lantern Wars”" in gone
    assert "You follow nothing yet" in gone
    refused = sam.post("/follows/1/update", data={"csrf_token": csrf_token(sam, "/follows"), "mode": "automatic"})
    assert "not followed any more" in text(sam.get(refused.headers["Location"]))


def test_an_author_follow_is_a_pick_then_suggestions_are_accepted_as_both_or_dismissed(web, csrf_token):
    app, sam, world, writer, reader, session = web
    picker = text(sam.get("/follows/author?name=Ada+Quill"))
    assert "Several people share a name" in picker and "12 works" in picker
    assert "best known for “Lantern Hill”" in picker
    post(sam, csrf_token, "/follows/author", referer="/follows/author?name=Ada+Quill", author_key="OL7A", name=ADA,
         formats="book")
    world.author = [*world.author, work("Brand New Novel", None, "OL20W"), work("Newer Novel", None, "OL21W")]
    post(sam, csrf_token, "/follows/1/sync", back="/follows")

    tab = text(sam.get("/follows?tab=suggestions"))
    home = text(sam.get("/"))
    first, second = re.findall(r"/follows/entries/(\d+)/accept", tab)[:2]
    _, got = post(sam, csrf_token, f"/follows/entries/{first}/accept", referer="/follows?tab=suggestions",
                  formats="book,audiobook")
    _, gone = post(sam, csrf_token, f"/follows/entries/{second}/dismiss", referer="/follows?tab=suggestions")
    stale = sam.post(f"/follows/entries/{first}/accept",
                     data={"csrf_token": csrf_token(sam, "/follows"), "formats": "book"})

    assert "Suggestions (2)" in tab and "Brand New Novel" in tab and "Both" in tab and "Dismiss" in tab
    assert "2 suggestions" in home and "waiting for an answer" in home
    assert got.count("added and wanted") == 2 and "Ebooks" in got and "audiobooks" in got
    assert "Dismissed" in gone and "No suggestions" in gone
    assert "is wanted, not a suggestion any more" in text(sam.get(stale.headers["Location"]))


def test_the_series_page_and_the_author_page_offer_follow_and_every_page_has_no_script_and_tokens(web, csrf_token):
    app, sam, world, writer, reader, session = web
    from libraryassembler.finding import getting

    with app.app_context():
        got = getting.get_work(session, SAM, HILL, ["book"])
        session.commit()
        series_id = got[0].media.series_memberships[0].series_id
    series_page = text(sam.get(f"/series/{series_id}"))
    author_page = text(sam.get(f"/authors?name={ADA.replace(' ', '+')}"))

    assert "Follow this series" in series_page and 'name="series_key" value="OL900L"' in series_page
    assert "Follow this author" in author_page
    for path in ("/follows", "/follows?tab=suggestions", "/follows/author?name=Ada+Quill"):
        body = sam.get(path).get_data(as_text=True)
        assert body.count("<script") == 2 and body.count('method="post"') == body.count("csrf_token"), path


def test_a_follow_says_why_it_is_unavailable_when_no_provider_lists_works(web):
    app, sam, world, *_ = web
    del World.author_works
    try:
        refused = sam.get("/follows/author?name=Ada+Quill")
    finally:
        World.author_works = lambda self, key: self.author

    assert refused.status_code == 303 and "switched on" in text(sam.get(refused.headers["Location"]))


# --- the API ------------------------------------------------------------------------------------------------------


def call(app, key, method, path, **kwargs):
    return getattr(app.test_client(), method)(f"/api/v1{path}", headers={"Authorization": f"Bearer {key}"}, **kwargs)


def test_the_api_makes_lists_syncs_and_ends_a_follow_and_a_read_only_key_cannot_change_one(web):
    app, _, world, writer, reader, session = web

    made = call(app, writer, "post", "/follows", json={"target": "series", "key": "OL900L", "formats": ["book"]})
    body = made.get_json()
    world.series = [HILL, RISE, FALL]
    synced = call(app, writer, "post", f"/follows/{body['id']}/sync").get_json()
    one = call(app, reader, "get", f"/follows/{body['id']}").get_json()
    listed = call(app, reader, "get", "/follows").get_json()
    patched = call(app, writer, "patch", f"/follows/{body['id']}", json={"mode": "suggest"}).get_json()
    paused = call(app, writer, "post", f"/follows/{body['id']}/pause").get_json()
    resumed = call(app, writer, "post", f"/follows/{body['id']}/resume").get_json()
    ended = call(app, writer, "post", f"/follows/{body['id']}/unfollow").get_json()

    assert made.status_code == 200 and body["name"] == "The Lantern Wars" and body["mode"] == "automatic"
    assert [entry["state"] for entry in body["entries"]] == ["listed", "listed"]
    assert (synced["ok"], synced["new"], synced["wanted"]) == (True, 1, 1)
    assert {entry["title"]: entry["state"] for entry in one["entries"]}["Lantern Fall"] == "wanted"
    assert [item["id"] for item in listed["items"]] == [body["id"]] and patched["mode"] == "suggest"
    assert (paused["state"], resumed["state"], ended["state"]) == ("paused", "active", "ended")
    for method, path in (("post", "/follows"), ("post", "/follows/1/sync"), ("patch", "/follows/1"),
                         ("post", "/follows/1/pause"), ("post", "/follows/1/unfollow"),
                         ("post", "/follows/1/backfill"), ("post", "/follows/entries/1/accept"),
                         ("post", "/follows/entries/1/dismiss")):
        assert call(app, reader, method, path, json={"target": "series", "key": "OL900L"}).status_code == 403, path
    assert call(app, writer, "get", "/follows/99").status_code == 404


def test_the_api_authors_suggestions_backfill_and_refusals(web):
    app, _, world, writer, reader, session = web

    cands = call(app, reader, "get", "/follows/authors?name=Ada").get_json()
    body = {"target": "author", "key": "OL7A", "name": ADA, "formats": ["book"]}
    made = call(app, writer, "post", "/follows", json=body).get_json()
    world.author = [*world.author, work("Brand New Novel", None, "OL20W")]
    call(app, writer, "post", f"/follows/{made['id']}/sync")
    [suggestion] = call(app, reader, "get", "/follows/suggestions").get_json()["items"]
    plan = call(app, reader, "get", f"/follows/{made['id']}/backfill").get_json()
    done = call(app, writer, "post", f"/follows/{made['id']}/backfill").get_json()
    accepted = call(app, writer, "post", f"/follows/entries/{suggestion['id']}/accept", json={"formats": ["book"]})
    again = call(app, writer, "post", f"/follows/entries/{suggestion['id']}/accept", json={})
    twice = call(app, writer, "post", "/follows", json={"target": "author", "key": "OL7A", "name": ADA})

    assert cands["items"][0]["key"] == "OL7A" and cands["items"][0]["work_count"] == 12
    assert made["mode"] == "suggest" and suggestion["title"] == "Brand New Novel"
    assert [(part["kind"], len(part["to_get"])) for part in plan["parts"]] == [("book", 2)]
    assert [(part["kind"], part["queued"]) for part in done["parts"]] == [("book", 2)]
    assert accepted.get_json()["results"][0]["result"] == "made"
    assert again.status_code == 409 and again.get_json()["reason"] == "follow_entry_not_suggested"
    assert twice.status_code == 409 and twice.get_json()["reason"] == "follow_exists"
