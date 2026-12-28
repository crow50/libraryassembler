# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""The cover (#266): the file's own picture first (decided in #26), a member's choice or upload wins, an upload is checked
to be a picture and limited in size, and every choice is a revision that shows in History and can be taken back."""
from __future__ import annotations

import io
import re
import zipfile

import pytest
from libraryassembler.library import covers, fields
from libraryassembler.provenance import history
from libraryassembler.refusal import Refusal

from test_placement import ADMIN
from test_recycle import library
from test_undo import library_file, placed_book

JPEG = b"\xff\xd8\xff\xe0" + b"embedded-picture" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"my-own-picture" * 100
CONTAINER = ('<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
             '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
             '</rootfiles></container>')
OPF = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
       '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>The Way of Kings</dc:title>'
       '<dc:creator>Brandon Sanderson</dc:creator><meta name="cover" content="cover-img"/></metadata>'
       '<manifest><item id="cover-img" href="images/cover.jpg" media-type="image/jpeg"/></manifest></package>')


def epub_with_cover() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", CONTAINER)
        book.writestr("OEBPS/content.opf", OPF)
        book.writestr("OEBPS/images/cover.jpg", JPEG)
    return out.getvalue()


@pytest.fixture
def with_cover(library, monkeypatch, tmp_path):
    """A placed book whose file now carries a cover, and a data directory of its own for the pictures."""
    app, session, tmp = library
    monkeypatch.setattr(covers, "folder", lambda: _folder(tmp_path))
    arrival, item = placed_book(session, tmp)
    library_file(tmp).write_bytes(epub_with_cover())
    # No network, whatever the test does: Open Library has nothing.
    app.extensions[covers.EXTENSION_KEY] = lambda url: None
    return app, session, tmp, item.media_id


def _folder(base):
    path = base / "covers"
    path.mkdir(exist_ok=True)
    return path


def test_with_nobody_having_chosen_the_cover_in_the_file_is_used(with_cover):
    app, session, tmp, media_id = with_cover

    path = covers.cover_path(session, media_id)

    assert path is not None and path.read_bytes() == JPEG and path.name == f"embedded-{media_id}.jpg"
    from libraryassembler.library.models import Media

    assert covers.candidates(session, session.get(Media, media_id))["embedded"] is True


def test_an_upload_is_checked_kept_chosen_as_a_revision_and_can_be_taken_back(with_cover):
    app, session, tmp, media_id = with_cover

    covers.upload(session, ADMIN, media_id, PNG)

    chosen = covers.chosen(session, media_id)
    path = covers.cover_path(session, media_id)
    assert chosen.startswith("upload:") and path.read_bytes() == PNG and path.suffix == ".png"
    assert history.field_origin(session, media_id, "cover").current.origin == "person"

    fields.revert(session, ADMIN, media_id, "cover")

    assert covers.chosen(session, media_id) is None
    assert covers.cover_path(session, media_id).read_bytes() == JPEG  # the file's own again


@pytest.mark.parametrize("data, why", [
    (b"", "is empty"),
    (b"GIF89a" + b"x" * 2000, "not a JPEG, PNG or WebP"),
    (b"<html>" + b"x" * 2000, "not a JPEG, PNG or WebP"),
    (b"\xff\xd8\xff" + b"x" * (covers.MAX_UPLOAD + 10), "bigger than"),
    (b"\x89PNG\r\n\x1a\n", "not a JPEG, PNG or WebP"),  # a picture header and nothing else
])
def test_what_is_not_a_picture_or_is_too_big_is_refused_before_anything_is_kept(with_cover, data, why):
    app, session, tmp, media_id = with_cover

    with pytest.raises(Refusal) as refused:
        covers.upload(session, ADMIN, media_id, data)

    assert refused.value.code == "cover_invalid" and why in refused.value.detail
    assert covers.chosen(session, media_id) is None
    assert not list(covers.folder().glob("upload-*"))


def test_choosing_the_providers_cover_needs_an_isbn_and_the_file_cover_needs_a_cover(with_cover):
    app, session, tmp, media_id = with_cover

    covers.choose(session, ADMIN, media_id, "embedded")
    assert covers.chosen(session, media_id) == "embedded"
    with pytest.raises(Refusal) as refused:
        covers.choose(session, ADMIN, media_id, "provider")  # the placed book has no ISBN
    assert refused.value.code == "cover_not_available"
    with pytest.raises(Refusal):
        covers.choose(session, ADMIN, media_id, "anything")


def test_a_book_with_no_cover_in_its_file_has_none_until_a_picture_is_uploaded(library, monkeypatch, tmp_path):
    app, session, tmp = library
    monkeypatch.setattr(covers, "folder", lambda: _folder(tmp_path))
    app.extensions[covers.EXTENSION_KEY] = lambda url: None
    arrival, item = placed_book(session, tmp)

    assert covers.cover_path(session, item.media_id) is None
    covers.upload(session, ADMIN, item.media_id, PNG)
    assert covers.cover_path(session, item.media_id).read_bytes() == PNG


# --- the page and the API ----------------------------------------------------------------------------------------------


@pytest.fixture
def signed_in(with_cover, add_member, sign_in, csrf_token):
    app, session, tmp, media_id = with_cover
    session.commit()
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    assert sign_in(browser, "Sam").status_code == 303

    def make_key(scope):
        browser.post("/account/keys", data={"csrf_token": csrf_token(browser, "/account"), "label": scope,
                                            "scope": scope, "expiry": "never"})
        return re.findall(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}", browser.get("/account").get_data(as_text=True))[-1]

    return browser, media_id, csrf_token, make_key("read_write"), make_key("read_only"), app


def test_the_page_uploads_and_serves_a_picture_and_refuses_a_bad_one(signed_in):
    browser, media_id, token, writer, reader, app = signed_in

    assert "A picture of your own" in browser.get(f"/media/{media_id}").get_data(as_text=True)
    sent = browser.post(f"/media/{media_id}/cover/upload", data={
        "csrf_token": token(browser, f"/media/{media_id}"), "picture": (io.BytesIO(PNG), "mine.png")},
        content_type="multipart/form-data")
    assert sent.status_code == 303
    served = browser.get(f"/media/{media_id}/cover")
    assert served.status_code == 200 and served.mimetype == "image/png" and served.data == PNG

    bad = browser.post(f"/media/{media_id}/cover/upload", data={
        "csrf_token": token(browser, f"/media/{media_id}"), "picture": (io.BytesIO(b"not a picture" * 200), "x.png")},
        content_type="multipart/form-data")
    assert bad.status_code == 303
    assert "not a JPEG, PNG or WebP" in browser.get(bad.headers["Location"]).get_data(as_text=True).replace("&nbsp;", " ")
    assert browser.get(f"/media/{media_id}/cover").data == PNG  # nothing changed


def test_the_api_lists_chooses_and_uploads_covers_and_a_read_only_key_cannot(signed_in):
    browser, media_id, token, writer, reader, app = signed_in
    client = app.test_client()

    def call(method, key, path, **kwargs):
        return getattr(client, method)(path, headers={"Authorization": f"Bearer {key}"}, **kwargs)

    listed = call("get", reader, f"/api/v1/media/{media_id}/cover/choices").get_json()
    assert listed == {"chosen": None, "embedded": True, "provider": False, "upload": False}
    assert call("post", reader, f"/api/v1/media/{media_id}/cover", json={"source": "embedded"}).status_code == 403
    assert call("put", reader, f"/api/v1/media/{media_id}/cover", data=PNG).status_code == 403
    assert call("post", writer, f"/api/v1/media/{media_id}/cover", json={"source": "provider"}).get_json()[
        "reason"] == "cover_not_available"
    done = call("put", writer, f"/api/v1/media/{media_id}/cover", data=PNG).get_json()
    assert done["chosen"].startswith("upload:") and done["upload"] is True
    picture = call("get", reader, f"/api/v1/media/{media_id}/cover")
    assert picture.status_code == 200 and picture.mimetype == "image/png"
    assert call("put", writer, f"/api/v1/media/{media_id}/cover", data=b"nope").get_json()["reason"] == "cover_invalid"
