"""The retrieval API and the health panel (#205, spec 4.15 and 4.14): requests, the wanted list, interactive search and
a pick, grabs, the blocklist, and the health of every connection. Every call is tried with a read-write and a read-only
key; secrets never appear in an answer.
"""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone

from libraryassembler.retrieval import connections, grabs, indexers
from libraryassembler.retrieval.models import Indexer

from test_getting import ADMIN, MOBI, NAME, home  # noqa: F401  (fixture: the household with something to fetch)
from test_grabs import KINGS, SANDERSON
from test_recycle import house, library  # noqa: F401,F811  (fixtures)

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def call(home, key, method, path, **kwargs):  # noqa: F811
    client = home.app.test_client()
    return getattr(client, method)(f"/api/v1{path}", headers={"Authorization": f"Bearer {key}"}, **kwargs)


# --- requests and the wanted list ---------------------------------------------------------------------------------


def test_a_request_makes_the_media_wants_it_and_says_what_happened(home):  # noqa: F811
    body = {"kind": "book", "title": "Elantris", "authors": [SANDERSON], "isbn": "9780765350374"}

    made = call(home, home.writer, "post", "/requests", json=body)
    again = call(home, home.writer, "post", "/requests", json=body)

    assert made.status_code == 200 and made.get_json()["result"] == "made"
    assert made.get_json()["media"]["wanted"] is True and made.get_json()["media"]["title"] == "Elantris"
    assert again.get_json()["result"] == "already wanted"
    assert call(home, home.reader, "post", "/requests", json=body).status_code == 403
    assert call(home, home.writer, "post", "/requests", json={"kind": "comic", "title": "X"}).get_json()["reason"] == (
        "media_kind_invalid")


def test_the_wanted_list_says_where_each_stands_and_pages(home):  # noqa: F811
    grabs.tick(home.session, NOW, transport=home.feed)
    home.session.commit()
    home.fake.progress("fake-1", 0.25)
    grabs.tick(home.session, NOW + timedelta(minutes=1), transport=home.feed)
    home.session.commit()
    call(home, home.writer, "post", "/requests", json={"kind": "book", "title": "Elantris", "authors": [SANDERSON]})

    listed = call(home, home.reader, "get", "/wanted?limit=1")
    page = listed.get_json()

    assert listed.status_code == 200 and len(page["items"]) == 1 and page["next_cursor"]
    first = page["items"][0]
    assert (first["state"], first["label"], first["progress"], first["media"]["title"]) == (
        "downloading", "downloading 25%", 0.25, KINGS)
    assert first["grab_id"] == 1
    second = call(home, home.reader, "get", f"/wanted?limit=1&cursor={page['next_cursor']}").get_json()["items"][0]
    assert second["media"]["title"] == "Elantris" and second["state"] in ("searching", "waiting")


def test_want_and_unwant_are_read_write_and_unwanting_does_not_stop_a_download(home):  # noqa: F811
    grabs.tick(home.session, NOW, transport=home.feed)
    home.session.commit()
    path = f"/media/{home.book.id}"

    assert call(home, home.reader, "post", f"{path}/unwant").status_code == 403
    off = call(home, home.writer, "post", f"{path}/unwant").get_json()
    assert off["media"]["wanted"] is False and off["state"] == "downloading"  # still being fetched
    on = call(home, home.writer, "post", f"{path}/want").get_json()
    assert on["media"]["wanted"] is True
    assert call(home, home.writer, "post", "/media/999/want").status_code == 404


# --- search and pick ------------------------------------------------------------------------------------------------


def test_interactive_search_lists_candidates_with_reasons_and_a_pick_makes_a_grab(home):  # noqa: F811
    path = f"/media/{home.book.id}"

    assert call(home, home.reader, "post", f"{path}/search").status_code == 403
    found = call(home, home.writer, "post", f"{path}/search").get_json()

    titles = [(item["title"], item["accepted"], item["reason_code"]) for item in found["candidates"]]
    assert titles[0][:2] == (NAME, True) and titles[1][:2] == (MOBI, True)
    assert titles[2][1:] == (False, "release_name_mismatch") and "does not match" in found["candidates"][2]["reason"]
    assert found["notes"] == []

    rejected = found["candidates"][2]["release_id"]
    refused = call(home, home.writer, "post", f"{path}/grabs", json={"release_id": rejected})
    assert (refused.status_code, refused.get_json()["reason"]) == (409, "release_name_mismatch")
    assert call(home, home.reader, "post", f"{path}/grabs", json={"release_id": rejected}).status_code == 403
    assert call(home, home.writer, "post", f"{path}/grabs", json={"release_id": 999}).status_code == 404

    forced = call(home, home.writer, "post", f"{path}/grabs", json={"release_id": rejected, "force": True})
    assert forced.status_code == 200
    grab = forced.get_json()
    assert (grab["state"], grab["forced"], grab["intent"], grab["client"], grab["protocol"]) == (
        "grabbed", True, "fill", "SAB", "usenet")
    again = call(home, home.writer, "post", f"{path}/grabs", json={"release_id": found["candidates"][0]["release_id"]})
    assert (again.status_code, again.get_json()["reason"]) == (409, "grab_already_in_progress")


def test_an_indexer_that_does_not_answer_is_a_note_not_an_error(home):  # noqa: F811
    indexer = home.session.query(Indexer).one()
    connections.set_indexer_enabled(home.session, ADMIN, indexer.id, False)
    home.session.commit()

    found = call(home, home.writer, "post", f"/media/{home.book.id}/search").get_json()

    assert found["candidates"] == [] and found["notes"] == ["Usenet is switched off"]


# --- grabs and the blocklist ----------------------------------------------------------------------------------------


def test_grabs_are_listed_read_and_cancelled_and_the_blocklist_is_read_and_a_block_removed(home):  # noqa: F811
    grabs.tick(home.session, NOW, transport=home.feed)
    home.session.commit()
    home.fake.fail("fake-1", "Aborted, cannot be completed")
    grabs.tick(home.session, NOW + timedelta(minutes=1), transport=home.feed)
    home.session.commit()

    listed = call(home, home.reader, "get", "/grabs").get_json()["items"]
    assert [(item["id"], item["state"]) for item in listed][-1] == (1, "failed")
    failed = call(home, home.reader, "get", "/grabs/1").get_json()
    assert failed["reason_code"] == "grab_usenet_failure" and "Aborted, cannot be completed" in failed["reason"]
    assert call(home, home.reader, "get", "/grabs/99").status_code == 404

    live = next(item for item in listed if item["state"] == "grabbed")
    assert call(home, home.reader, "post", f"/grabs/{live['id']}/cancel").status_code == 403
    cancelled = call(home, home.writer, "post", f"/grabs/{live['id']}/cancel")
    assert cancelled.get_json()["state"] == "cancelled"
    nothing = call(home, home.writer, "post", f"/grabs/{live['id']}/cancel")
    assert (nothing.status_code, nothing.get_json()["reason"]) == (409, "grab_not_cancellable")

    blocked = call(home, home.reader, "get", "/blocklist").get_json()["items"]
    assert [(item["release_name"], item["reason_code"], item["removed_at"]) for item in blocked] == [
        (NAME, "grab_usenet_failure", None)]
    entry = blocked[0]["id"]
    assert call(home, home.reader, "delete", f"/blocklist/{entry}").status_code == 403
    removed = call(home, home.writer, "delete", f"/blocklist/{entry}").get_json()
    assert removed["removed_at"] is not None
    assert call(home, home.writer, "delete", f"/blocklist/{entry}").get_json()["reason"] == "blocklist_entry_removed"


# --- health ---------------------------------------------------------------------------------------------------------


def test_connection_health_lists_everything_with_the_reason_and_never_a_secret(home):  # noqa: F811
    indexer = home.session.query(Indexer).one()
    indexers.failed(indexer, indexers.IndexerError("it refused the credentials", indexers.IndexerError.AUTH), NOW)
    home.session.commit()

    answer = call(home, home.reader, "get", "/health/connections")
    body = answer.get_json()

    assert answer.status_code == 200 and body["problems"] == 1
    by_name = {item["name"]: item for item in body["items"]}
    assert by_name["Usenet"]["ok"] is False and by_name["Usenet"]["state"] == "off"
    assert by_name["Usenet"]["reason_code"] == "connection_off_authentication_failed"
    assert "refused the library's credentials" in by_name["Usenet"]["reason"]
    assert by_name["SAB"]["ok"] is True and by_name["SAB"]["detail"] == "SABnzbd"
    assert {"Open Library", "Audnexus"} <= set(by_name)
    assert "key" not in " ".join(key for item in body["items"] for key in item if key != "kind")


def test_the_health_page_is_for_admins_and_the_home_page_counts_problems(home, add_member, sign_in):  # noqa: F811
    add_member(home.app, "Ana", role="admin")
    ana = home.app.test_client()
    sign_in(ana, "Ana")
    indexer = home.session.query(Indexer).one()
    indexers.failed(indexer, indexers.IndexerError("it refused the credentials", indexers.IndexerError.AUTH), NOW)
    home.session.commit()

    page = html.unescape(ana.get("/settings/health").get_data(as_text=True))
    assert "1 needs a look" in page and "Usenet" in page and "refused the library's credentials" in page
    assert "1 connection problem" in html.unescape(ana.get("/").get_data(as_text=True))
    assert home.clients["Sam"].get("/settings/health").status_code == 403
    assert "connection problem" not in html.unescape(home.clients["Sam"].get("/").get_data(as_text=True))


def test_the_retrieval_endpoints_are_in_the_openapi_document(home):  # noqa: F811
    paths = home.app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert {"/api/v1/requests", "/api/v1/wanted", "/api/v1/grabs", "/api/v1/grabs/{grab_id}",
            "/api/v1/grabs/{grab_id}/cancel", "/api/v1/blocklist", "/api/v1/blocklist/{entry_id}",
            "/api/v1/media/{media_id}/want", "/api/v1/media/{media_id}/unwant", "/api/v1/media/{media_id}/search",
            "/api/v1/media/{media_id}/grabs", "/api/v1/health/connections"} <= set(paths)
