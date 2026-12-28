"""Covers: fetched from Open Library once by the server, kept in the data directory, served by this app (#172).

The browser never contacts Open Library (ADR 0005). Nothing here reaches the network: a test hands the application a
fake fetcher through ``app.extensions``.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import ui
from libraryassembler.database import session_scope
from libraryassembler.library import covers, media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.settings import service as settings

SAM = Acting(Actor.member(2, "Sam"), Role.ADMIN, Through.WEB, 2)
PICTURE = b"\xff\xd8\xff" + b"c" * 2000
ISBN = "9780547928227"


class Fetcher:
    def __init__(self, answer=PICTURE):
        self.answer, self.urls = answer, []

    def __call__(self, url):
        self.urls.append(url)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


@pytest.fixture
def house(ready_app, add_member, sign_in, tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path))
    add_member(ready_app, "Ana", role="admin")
    add_member(ready_app, "Sam", role="member")
    browser = ready_app.test_client()
    assert sign_in(browser, "Sam").status_code == 303
    fetcher = Fetcher()
    ready_app.extensions[covers.EXTENSION_KEY] = fetcher
    return ready_app, browser, fetcher


def make(app, *, isbn: str | None = ISBN, title: str = "The Hobbit", kind: str = "book",
         work: str | None = None) -> int:
    pairs = [("isbn", isbn)] if isbn else []
    with app.app_context(), session_scope(app) as session:
        return media_service.create_media(session, SAM, kind=kind, title=title, authors="J. R. R. Tolkien",
                                          identifier_pairs=pairs, work=work).id


def test_a_cover_is_fetched_by_isbn_once_kept_and_served_as_a_picture(house, tmp_path):
    app, browser, fetcher = house
    media_id = make(app)

    first = browser.get(f"/media/{media_id}/cover")
    second = browser.get(f"/media/{media_id}/cover")

    assert first.status_code == 200 and first.mimetype == "image/jpeg" and first.data == PICTURE
    assert second.status_code == 200 and second.data == PICTURE
    assert fetcher.urls == [f"https://covers.openlibrary.org/b/isbn/{ISBN}-M.jpg?default=false"]  # one request, ever
    assert (tmp_path / "covers" / f"{ISBN}.jpg").read_bytes() == PICTURE
    assert "private" in first.headers["Cache-Control"]  # a household's covers are not for a shared cache


def test_a_media_with_no_isbn_has_no_cover_and_nothing_is_asked(house):
    app, browser, fetcher = house

    assert browser.get(f"/media/{make(app, isbn=None)}/cover").status_code == 404
    assert browser.get("/media/9999/cover").status_code == 404
    assert fetcher.urls == []


def test_an_audiobook_with_no_isbn_wears_the_cover_of_the_ebook_of_the_same_work(house, tmp_path):
    app, browser, fetcher = house
    ebook = make(app, work="openlibrary:OL1W")
    audiobook = make(app, isbn=None, kind="audiobook", work="openlibrary:OL1W")
    other = make(app, isbn=None, kind="audiobook", title="Something Else", work="openlibrary:OL2W")
    loose = make(app, isbn=None, kind="audiobook", title="No Work At All")

    mine = browser.get(f"/media/{audiobook}/cover")
    theirs = browser.get(f"/media/{ebook}/cover")

    assert mine.status_code == 200 and mine.data == PICTURE == theirs.data
    assert len(fetcher.urls) == 1  # one picture, one request, for both formats
    assert browser.get(f"/media/{other}/cover").status_code == 404  # another work's ebook is not its cover
    assert browser.get(f"/media/{loose}/cover").status_code == 404
    assert len(list((tmp_path / "covers").iterdir())) == 1


def test_no_cover_at_open_library_is_remembered_for_a_month(house, tmp_path):
    app, browser, fetcher = house
    fetcher.answer = None
    media_id = make(app)

    assert browser.get(f"/media/{media_id}/cover").status_code == 404
    assert browser.get(f"/media/{media_id}/cover").status_code == 404
    assert len(fetcher.urls) == 1

    marker = tmp_path / "covers" / f"{ISBN}.none"
    old = (datetime.now(timezone.utc) - covers.RETRY_AFTER - timedelta(days=1)).timestamp()
    import os
    os.utime(marker, (old, old))
    assert browser.get(f"/media/{media_id}/cover").status_code == 404
    assert len(fetcher.urls) == 2  # a month on, it asks again


def test_an_outage_is_not_remembered_as_no_cover(house):
    app, browser, fetcher = house
    fetcher.answer = covers.CoverUnavailable("it could not be reached")
    media_id = make(app)

    assert browser.get(f"/media/{media_id}/cover").status_code == 404
    fetcher.answer = PICTURE
    assert browser.get(f"/media/{media_id}/cover").status_code == 200
    assert len(fetcher.urls) == 2


def test_something_that_is_not_a_jpeg_is_not_kept(house, tmp_path):
    app, browser, fetcher = house
    fetcher.answer = b"<html>not a picture</html>" * 100
    media_id = make(app)

    assert browser.get(f"/media/{media_id}/cover").status_code == 404
    assert not (tmp_path / "covers" / f"{ISBN}.jpg").exists()


def test_a_switched_off_open_library_is_not_asked(house):
    app, browser, fetcher = house
    media_id = make(app)
    with app.app_context(), session_scope(app) as session:
        settings.change(session, SAM, {"open_library_enabled": False})

    assert browser.get(f"/media/{media_id}/cover").status_code == 404
    assert fetcher.urls == []


def test_the_pages_are_closed_to_somebody_who_is_not_signed_in(house):
    app, _, fetcher = house
    media_id = make(app)

    response = app.test_client().get(f"/media/{media_id}/cover")

    assert response.status_code in (302, 303, 401) and fetcher.urls == []


def test_the_api_serves_the_same_picture_to_a_key_and_refuses_everyone_else(house, csrf_token):
    app, browser, _ = house
    media_id = make(app)
    browser.post("/account/keys", data={"csrf_token": csrf_token(browser, "/account"), "label": "reader",
                                        "scope": "read_only", "expiry": "never"})
    key = KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]
    headers = {"Authorization": f"Bearer {key}"}

    found = app.test_client().get(f"/api/v1/media/{media_id}/cover", headers=headers)
    missing = app.test_client().get("/api/v1/media/9999/cover", headers=headers)
    nobody = app.test_client().get(f"/api/v1/media/{media_id}/cover")

    assert found.status_code == 200 and found.mimetype == "image/jpeg" and found.data == PICTURE
    assert missing.status_code == 404 and nobody.status_code == 401


def test_the_library_page_asks_this_application_for_covers_not_another_host(house):
    app, browser, _ = house
    media_id = make(app)

    page = browser.get("/").get_data(as_text=True)

    assert f'src="/media/{media_id}/cover"' in page and "openlibrary" not in page.lower()


# --- times, badges ------------------------------------------------------------------------------------------------


def test_a_time_is_a_time_element_with_utc_text_for_a_browser_with_no_script():
    moment = datetime(2026, 12, 27, 14, 5, tzinfo=timezone(timedelta(hours=-5)))

    shown = str(ui.local_time(moment))

    assert shown == '<time datetime="2026-12-27T19:05:00Z" data-style="datetime">27 Dec 2026, 19:05 UTC</time>'
    assert str(ui.local_time(datetime(2026, 1, 2, 3, 4), "date")) == (
        '<time datetime="2026-01-02T03:04:00Z" data-style="date">2 Jan 2026</time>')  # a naive moment is UTC
    assert str(ui.local_time(None)) == ""


def test_a_sentence_with_a_utc_time_in_it_shows_the_time_in_the_viewers_zone_and_nothing_else_changes():
    from libraryassembler.timefmt import with_local_times

    shown = str(with_local_times("The next try is at 2026-12-28 00:08 UTC, <b>not</b> before."))

    assert shown == (
        'The next try is at <time datetime="2026-12-28T00:08:00Z" data-style="datetime">28 Dec 2026, 00:08 UTC</time>,'
        " &lt;b&gt;not&lt;/b&gt; before.")
    assert str(with_local_times("Nothing to convert & nothing lost")) == "Nothing to convert &amp; nothing lost"
