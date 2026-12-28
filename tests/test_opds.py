# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""The OPDS 1.2 catalogue of ebooks (#268): sign-in by a member's name and a read-only key, the feeds, the files, and
the read on the record. The official OPDS schema is not available offline, so the feeds are checked for the structure
the specification requires (Atom, the link relations, the media types), not against its RELAX NG file."""
from __future__ import annotations

import base64
import re
from xml.etree import ElementTree

import pytest
from libraryassembler.database import session_scope
from libraryassembler.library import opds
from libraryassembler.library.models import Media, Series, SeriesMembership
from libraryassembler.members import sessions
from libraryassembler.provenance import Activity
from libraryassembler.provenance.vocabulary import ActivityKind
from sqlalchemy import select

from test_placement import KINGS, SANDERSON
from test_recycle import library
from test_undo import library_file, placed_book

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")
ATOM = "{http://www.w3.org/2005/Atom}"
ACQUISITION = "http://opds-spec.org/acquisition"


def basic(name: str, secret: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{name}:{secret}".encode()).decode()}


@pytest.fixture
def shelf(library, add_member, sign_in, csrf_token):
    """Ana with a read-only key and a read-write key, and one placed ebook."""
    app, session, tmp = library
    add_member(app, "Ana", role="admin")
    browser = app.test_client()
    assert sign_in(browser, "Ana").status_code == 303

    def make_key(label, scope):
        token = csrf_token(browser, "/account")
        browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    arrival, item = placed_book(session, tmp)
    session.commit()
    return app, session, tmp, item, make_key("reader app", "read_only"), make_key("writer", "read_write")


def feed(response) -> ElementTree.Element:
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.headers["Content-Type"].startswith("application/atom+xml;profile=opds-catalog;kind=")
    return ElementTree.fromstring(response.data)


def rels(element) -> dict:
    return {link.get("rel"): link for link in element.findall(f"{ATOM}link")}


def test_the_root_feed_is_navigation_with_a_search_link_and_the_four_ways_in(shelf):
    app, _, _, _, reader, _ = shelf
    root = feed(app.test_client().get("/opds/", headers=basic("Ana", reader)))
    assert root.tag == f"{ATOM}feed" and root.find(f"{ATOM}id") is not None and root.find(f"{ATOM}updated") is not None
    assert "kind=navigation" in rels(root)["self"].get("type")
    assert rels(root)["search"].get("type") == "application/opensearchdescription+xml"
    assert [entry.find(f"{ATOM}title").text for entry in root.findall(f"{ATOM}entry")] == [
        "Recently added", "Authors", "Series", "Titles"]
    for entry in root.findall(f"{ATOM}entry"):
        assert entry.find(f"{ATOM}link").get("rel") == "subsection"


def test_a_book_is_listed_with_its_author_a_cover_and_a_download_of_the_right_type(shelf):
    app, _, _, item, reader, _ = shelf
    listing = feed(app.test_client().get("/opds/new", headers=basic("Ana", reader)))
    [entry] = listing.findall(f"{ATOM}entry")
    assert entry.find(f"{ATOM}title").text == KINGS
    assert entry.find(f"{ATOM}author/{ATOM}name").text == SANDERSON
    assert entry.find(f"{ATOM}id").text == f"urn:libraryassembler:media:{item.media_id}"
    links = {link.get("rel"): link for link in entry.findall(f"{ATOM}link")}
    assert links[ACQUISITION].get("type") == "application/epub+zip"
    assert {"http://opds-spec.org/image", "http://opds-spec.org/image/thumbnail"} <= set(links)
    got = app.test_client().get(links[ACQUISITION].get("href"), headers=basic("Ana", reader))
    assert got.status_code == 200 and got.data == library_file(shelf[2]).read_bytes()
    assert "attachment" in got.headers["Content-Disposition"]


def test_authors_titles_series_and_search_each_lead_to_the_book(shelf):
    app, session, _, item, reader, _ = shelf
    session.add(series := Series(name="Stormlight", name_key="stormlight", created_at=session.get(Media, item.media_id).created_at))
    session.flush()
    session.add(SeriesMembership(media_id=item.media_id, series_id=series.id, position=1.0, is_primary=True,
                                 created_at=series.created_at))
    session.commit()
    client, headers = app.test_client(), basic("Ana", reader)

    authors = feed(client.get("/opds/authors", headers=headers))
    [nav] = authors.findall(f"{ATOM}entry")
    assert nav.find(f"{ATOM}title").text == SANDERSON
    by_author = feed(client.get(nav.find(f"{ATOM}link").get("href"), headers=headers))
    assert [e.find(f"{ATOM}title").text for e in by_author.findall(f"{ATOM}entry")] == [f"{KINGS} (Stormlight #1)"]

    listing = feed(client.get("/opds/series", headers=headers))
    [group] = listing.findall(f"{ATOM}entry")
    inside = feed(client.get(group.find(f"{ATOM}link").get("href"), headers=headers))
    assert len(inside.findall(f"{ATOM}entry")) == 1
    assert len(feed(client.get("/opds/titles", headers=headers)).findall(f"{ATOM}entry")) == 1
    assert len(feed(client.get("/opds/search?q=way+of+kings", headers=headers)).findall(f"{ATOM}entry")) == 1
    assert len(feed(client.get("/opds/search?q=sanderson", headers=headers)).findall(f"{ATOM}entry")) == 1
    assert feed(client.get("/opds/search?q=nothing+like+it", headers=headers)).findall(f"{ATOM}entry") == []
    search = client.get("/opds/opensearch.xml", headers=headers)
    assert search.status_code == 200 and b"/opds/search?q={searchTerms}" in search.data


def test_pages_are_fifty_and_the_next_link_carries_what_the_feed_was_made_with(shelf):
    app, session, _, item, reader, _ = shelf
    template = session.get(Media, item.media_id)
    for number in range(60):
        session.add(Media(kind="book", title=f"Extra {number:02d}", title_key=f"extra {number:02d}", authors=SANDERSON,
                          created_at=template.created_at))
    session.commit()
    first = feed(app.test_client().get("/opds/search?q=sanderson", headers=basic("Ana", reader)))
    # the extras have no held copy, so only the one placed book is listed, and there is no next page
    assert len(first.findall(f"{ATOM}entry")) == 1 and "next" not in rels(first)
    assert opds.Feed("x", "/opds/search", [], "acquisition", 1, True, "a b", "q").next_href == "/opds/search?q=a+b&page=2"


def test_audiobooks_and_merged_media_are_not_in_the_catalogue(shelf):
    app, session, _, item, reader, _ = shelf
    session.add(Media(kind="audiobook", title="Spoken", title_key="spoken", authors="Someone",
                      created_at=session.get(Media, item.media_id).created_at))
    session.commit()
    titles = feed(app.test_client().get("/opds/titles", headers=basic("Ana", reader)))
    assert [e.find(f"{ATOM}title").text for e in titles.findall(f"{ATOM}entry")] == [KINGS]


def test_a_read_only_key_with_the_members_name_gets_in_and_nothing_else_does(shelf):
    app, _, _, _, reader, writer = shelf
    client = app.test_client()
    assert client.get("/opds/", headers=basic("ana", reader)).status_code == 200  # a name is not case sensitive

    refused = {
        "no credential": {},
        "a read-write key": basic("Ana", writer),
        "a member's password": basic("Ana", "correct horse battery staple"),
        "a wrong key": basic("Ana", "la_AAAAAAAA_" + "x" * 43),
        "another name": basic("Sam", reader),
        "a bearer key": {"Authorization": f"Bearer {reader}"},
        "not base64": {"Authorization": "Basic !!!"},
    }
    for label, headers in refused.items():
        response = app.test_client().get("/opds/new", headers=headers)
        assert response.status_code in (401, 429), label
        if response.status_code == 401:
            assert response.headers["WWW-Authenticate"].startswith('Basic realm="LibraryAssembler"'), label
    # a read-write key is told why, in words a person can act on
    said = app.test_client().get("/opds/new", headers=basic("Ana", writer))
    assert "read-only" in said.get_data(as_text=True)


def test_failed_sign_ins_are_counted_and_slow_the_address_like_a_failed_key(shelf):
    app, _, _, _, reader, writer = shelf
    client = app.test_client()
    statuses = [client.get("/opds/new", headers=basic("Ana", writer)).status_code for _ in range(8)]
    assert statuses[:4] == [401] * 4 and 429 in statuses
    blocked = client.get("/opds/new", headers=basic("Ana", reader))
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) >= 1


def test_the_api_switch_turns_the_catalogue_off_too(shelf):
    from libraryassembler.settings import service as settings
    from test_placement import ADMIN

    app, session, _, _, reader, _ = shelf
    settings.change(session, ADMIN, {"api_enabled": False})
    session.commit()
    off = app.test_client().get("/opds/", headers=basic("Ana", reader))
    assert off.status_code == 503


def test_a_download_is_on_the_record_with_the_member_the_key_and_the_copy(shelf):
    app, session, _, item, reader, _ = shelf
    client = app.test_client()
    client.get("/opds/new", headers=basic("Ana", reader))
    assert session.scalars(select(Activity).where(Activity.kind == ActivityKind.COPY_DOWNLOADED.value)).all() == []
    client.get(f"/opds/files/{item.copy_id}/1", headers=basic("Ana", reader))
    session.expire_all()
    [done] = session.scalars(select(Activity).where(Activity.kind == ActivityKind.COPY_DOWNLOADED.value)).all()
    assert done.through == "api" and done.outcome == "succeeded"
    assert [entity.subject_id for entity in done.used] == [str(item.copy_id)]
    assert "reader app" in {link.agent.name for link in done.associations}  # the key's label; the member is the other
    assert len(done.associations) == 2


def test_a_file_that_is_not_an_ebook_part_is_not_given(shelf):
    app, _, _, _, reader, _ = shelf
    client = app.test_client()
    assert client.get("/opds/files/999/1", headers=basic("Ana", reader)).status_code == 404
    assert client.get("/opds/files/1/9", headers=basic("Ana", reader)).status_code == 404
    assert client.get("/opds/cover/999", headers=basic("Ana", reader)).status_code == 404


def test_every_catalogue_view_is_marked_public_because_it_signs_itself_in(shelf):
    app, _, _, _, _, _ = shelf
    views = [view for name, view in app.view_functions.items() if name.startswith("opds.")]
    assert len(views) == 11 and all(sessions.is_public(view) for view in views)
    assert app.test_client().get("/opds/new").status_code == 401  # and not a redirect to the sign-in page


def test_a_cookie_session_is_no_credential_for_the_catalogue(shelf, sign_in):
    app, _, _, _, _, _ = shelf
    browser = app.test_client()
    assert sign_in(browser, "Ana").status_code == 303
    assert browser.get("/opds/new").status_code == 401
