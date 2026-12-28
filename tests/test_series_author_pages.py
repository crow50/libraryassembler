"""The series and author pages (#157, spec section 5)."""
from __future__ import annotations

import html

import pytest
from libraryassembler.database import session_scope
from libraryassembler.library import authors, media as media_service, series as series_service
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through

SAM = Acting(Actor.member(1, "Sam"), Role.MEMBER, Through.WEB, 1)


@pytest.fixture
def house(ready_app, add_member, sign_in):
    app = ready_app
    add_member(app, "Sam", role="member")
    client = app.test_client()
    assert sign_in(client, "Sam").status_code == 303
    with app.app_context(), session_scope(app) as session:
        make = lambda kind, title, writers: media_service.create_media(  # noqa: E731
            session, SAM, kind=kind, title=title, authors=writers)
        kings = make("book", "The Way of Kings", "Brandon Sanderson")
        words = make("book", "Words of Radiance", "Brandon Sanderson")
        audio = make("audiobook", "The Way of Kings", "Brandon Sanderson; Kate Reading")
        make("book", "Elantris", "brandon  sanderson")
        make("book", "Dune", "Frank Herbert")
        make("book", "Unnamed Author Book", "Brandon Sandersonian")  # a different author whose name contains it
        series_service.link(session, SAM, words.id, "The Stormlight Archive", position=2)
        series_service.link(session, SAM, kings.id, "Stormlight Archive", position=1)
        series_service.link(session, SAM, audio.id, "stormlight archive", position=1)
        from libraryassembler.library.models import Copy

        session.add(Copy(media_id=kings.id, format="epub", state="organized", added_at=kings.created_at))
        ids = {"kings": kings.id, "words": words.id, "audio": audio.id}
    return app, client, ids


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


def test_an_author_page_lists_every_media_crediting_the_author_however_the_name_is_written(house):
    app, client, ids = house

    page = text(client.get("/authors?name=Brandon+Sanderson"))

    assert "<h1>Brandon Sanderson</h1>" in page and "4 in the library." in page
    for title in ("The Way of Kings", "Words of Radiance", "Elantris"):
        assert title in page
    assert page.index("<h2>Books</h2>") < page.index("<h2>Audiobooks</h2>") and "Dune" not in page
    assert "Unnamed Author Book" not in page  # a longer name that merely contains it is another author
    assert "Held" in page and "Not held" in page


def test_an_author_page_matches_without_regard_to_case_spacing_or_punctuation(house):
    app, client, _ = house

    assert "4 in the library." in text(client.get("/authors?name=%20BRANDON,%20sanderson!"))
    assert "Kate Reading" not in text(client.get("/authors?name=Frank+Herbert"))
    assert "Dune" in text(client.get("/authors?name=frank+herbert"))
    co_author = text(client.get("/authors?name=Kate+Reading"))
    assert "<h1>Kate Reading</h1>" in co_author and "The Way of Kings" in co_author


@pytest.mark.parametrize("query", ["", "?name=", "?name=%20%20", "?name=Nobody+At+All", "?name=%25", "?name=_"])
def test_an_author_with_no_works_or_no_name_says_so_instead_of_failing(house, query):
    app, client, _ = house

    response = client.get("/authors" + query)

    assert response.status_code == 200 and "has nothing by" in text(response) or "nothing by that author" in text(
        response)


def test_a_name_with_wildcard_characters_is_text_not_a_pattern(house):
    app, client, _ = house

    assert "4 in the library." not in text(client.get("/authors?name=B%25n"))
    assert authors.works_of(__import__("libraryassembler.database", fromlist=["x"]).get_session_factory(app)(),
                            "B_andon").works == []


def test_the_series_list_and_page_show_entries_in_reading_order_with_links(house):
    app, client, ids = house

    listing = text(client.get("/series"))
    page = text(client.get("/series/1"))

    assert "The Stormlight Archive" in listing and "3 in the library" in listing
    assert page.index("The Way of Kings") < page.index("Words of Radiance")
    assert "#1" in page and "#2" in page and f"/media/{ids['words']}" in page
    assert "held" in page and "audiobook" in page and "/authors?name=Brandon%20Sanderson" in page
    assert "asks Open Library for the whole series" in page


def test_a_series_that_is_not_there_is_a_404_with_the_reason(house):
    app, client, _ = house

    response = client.get("/series/99")

    assert response.status_code == 404 and "There is no series 99" in text(response)


def test_the_library_media_and_author_pages_link_to_the_series_and_the_author(house):
    app, client, ids = house

    home = text(client.get("/?sort=series"))
    media = text(client.get(f"/media/{ids['words']}"))
    author = text(client.get("/authors?name=Brandon+Sanderson"))

    assert 'href="/series/1"' in home and 'href="/series">Series</a>' in home
    assert 'href="/series/1">The Stormlight Archive</a> <span class="place">#2</span>' in media
    assert '/authors?name=Brandon%20Sanderson"' in media
    assert '/series/1">The Stormlight Archive #2' in author


def test_the_pages_need_a_signed_in_member(house):
    app, client, _ = house
    anonymous = app.test_client()

    for path in ("/series", "/series/1", "/authors?name=x"):
        assert anonymous.get(path).status_code == 303


def test_the_authors_api_lists_the_media_of_an_author_found_by_name(house):
    app, client, ids = house
    import re

    token = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/account").get_data(as_text=True)).group(1)
    client.post("/account/keys", data={"csrf_token": token, "label": "reader", "scope": "read_only", "expiry": "never"})
    key = re.search(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}", client.get("/account").get_data(as_text=True)).group(0)
    headers = {"Authorization": f"Bearer {key}"}

    found = app.test_client().get("/api/v1/authors?name=brandon sanderson", headers=headers).get_json()
    none = app.test_client().get("/api/v1/authors?name=Nobody", headers=headers).get_json()

    assert found["name"] == "Brandon Sanderson" and [m["title"] for m in found["media"]][:2] == [
        "Elantris", "The Way of Kings"]
    assert len(found["media"]) == 4 and none == {"name": "Nobody", "media": []}
    assert app.test_client().get("/api/v1/authors?name=x").status_code == 401
    assert app.test_client().get("/api/v1/authors", headers=headers).status_code == 400
