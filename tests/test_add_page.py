"""The Add page (#231): one search box, results by series, Get it as ebook, audiobook or both, the old Find address, the
manual form's new place. A fake provider knows a small invented world."""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.library.models import Media
from libraryassembler.metadata import service
from sqlalchemy import select

from test_finding_search import ADA, World
from test_recycle import house, library  # noqa: F401  (fixtures)


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def desk(house, library):  # noqa: F811
    app, session, _ = library
    _, clients, tmp, writer, reader = house
    world = World()
    app.extensions[service.EXTENSION_KEY] = [world]
    return app, clients["Sam"], session, world


def test_the_empty_page_is_one_search_box_with_the_other_ways_below_it(desk):
    app, sam, _, _ = desk

    page = text(sam.get("/add"))

    assert 'name="q"' in page and page.count('type="search"') == 1
    assert "Upload files" in page and "paste a want list" in page and "/add/manual" in page
    assert "Lantern" not in page and "Search" in page


def test_results_group_a_series_in_order_with_the_state_of_each_format_and_collections_folded_away(desk, csrf_token):
    app, sam, session, world = desk
    page = text(sam.get("/add?q=lantern"))

    assert page.index("The Lantern Wars") < page.index("Lantern Standalone")
    order = [page.index(f"{n}. Lantern") for n in ("1", "2", "3")]
    assert order == sorted(order)
    assert "3 books" in page and page.count("Not in the library") >= 6  # each of three works, in both formats
    assert "<details" in page and "boxed set" in page and "Lantern Hill, Lantern Rise, Lantern Fall" in page
    collections = page[page.index("<details"):]
    assert "Get “" not in collections  # a collection is never offered as one book
    # three books in the series, one standalone, and the series' own Get all and Follow
    assert page.count('name="formats" value="book,audiobook"') == 6
    assert 'value="9780575099036"' in page  # the one ISBN of the work
    assert page.count("isbn") >= 1 and "9780765326355" not in page  # not the other ISBN


def test_getting_both_formats_makes_two_wanted_media_and_returns_to_the_results_row(desk, csrf_token):
    app, sam, session, _ = desk
    page = sam.get("/add?q=lantern").get_data(as_text=True)
    form = re.search(r'<form class="get-it".*?</form>', page, re.S).group(0)
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form))

    response = sam.post("/add/get", data={**{k: html.unescape(v) for k, v in fields.items()},
                                          "formats": "book,audiobook"})

    assert response.status_code == 303
    location = response.headers["Location"]
    assert location.startswith("/add?q=lantern") and "#w-openlibrary-OL1W" in location
    after = text(sam.get(location.split("#")[0]))
    assert "“Lantern Hill”: ebook added and wanted" in after and "audiobook added and wanted" in after
    assert re.search(r'badge-ebook">Ebook</span>\s*<a [^>]*><span class="badge badge-(waiting|searching)"', after)
    session.expire_all()
    media = session.scalars(select(Media).where(Media.title == "Lantern Hill").order_by(Media.kind)).all()
    assert [(m.kind, m.wanted, m.work) for m in media] == [
        ("audiobook", True, "openlibrary:OL1W"), ("book", True, "openlibrary:OL1W")]
    first_row = after[after.index('id="w-openlibrary-OL1W"'):after.index('id="w-openlibrary-OL2W"')]
    assert 'value="book,audiobook"' not in first_row and "Get “Lantern Hill”" not in first_row  # nothing to get


def test_one_format_leaves_the_other_to_get_and_both_is_not_offered(desk, csrf_token):
    app, sam, session, _ = desk
    base = {"csrf_token": csrf_token(sam, "/add"), "title": "Lantern Rise", "authors": ADA,
            "work": "openlibrary:OL2W", "isbn": "9780765350374", "back": "/add?q=lantern", "formats": "audiobook"}
    sam.post("/add/get", data=base)

    row = text(sam.get("/add?q=lantern"))
    row = row[row.index('id="w-openlibrary-OL2W"'):row.index('id="w-openlibrary-OL3W"')]

    assert 'value="book"' in row and 'value="audiobook"' not in row and 'value="book,audiobook"' not in row
    assert 'badge-audiobook">Audiobook</span>' in row and "Not in the library" in row


def test_a_bad_get_is_refused_with_its_reason_and_a_back_address_outside_the_page_is_ignored(desk, csrf_token):
    app, sam, _, _ = desk

    refused = sam.post("/add/get", data={"csrf_token": csrf_token(sam, "/add"), "title": "X", "formats": "",
                                         "back": "//evil.example/add"})
    page = text(sam.get(refused.headers["Location"]))

    assert refused.headers["Location"].startswith("/add") and not refused.headers["Location"].startswith("//")
    assert "kind" in page.lower() and "flash-refusal" in page


def test_an_outage_and_nothing_found_and_a_blank_search_each_say_so(desk):
    app, sam, _, world = desk
    world.found = []

    assert "Nothing found for “zzzz”" in text(sam.get("/add?q=zzzz"))
    world.down = True
    outage = sam.get("/add?q=lantern")
    assert outage.status_code == 200 and "did not answer" in text(outage) and 'value="lantern"' in text(outage)
    assert "Search" in text(sam.get("/add?q=%20%20"))


def test_the_old_find_address_goes_to_the_new_page_with_what_was_typed(desk):
    _, sam, _, _ = desk

    assert sam.get("/find?title=kings&authors=sanderson").headers["Location"] == "/add?q=kings+sanderson"
    assert sam.get("/find?isbn=9780765326355").headers["Location"] == "/add?q=9780765326355"
    assert sam.get("/find").headers["Location"] == "/add"


def test_the_manual_form_lives_at_add_manual_and_the_pages_have_no_script_and_tokens(desk):
    _, sam, _, _ = desk
    made = sam.post("/add/manual", data={"csrf_token": re.search(
        r'name="csrf_token" value="([^"]+)"', sam.get("/add/manual").get_data(as_text=True)).group(1),
        "kind": "book", "title": "By Hand"})

    assert made.status_code == 303 and made.headers["Location"].startswith("/media/")
    for path in ("/add", "/add?q=lantern", "/add/manual"):
        body = sam.get(path).get_data(as_text=True)
        assert body.count("<script") == 2 and body.count('method="post"') == body.count("csrf_token"), path
        assert "http://" not in body.replace("http://www.w3.org", "") and "https://" not in body, path
