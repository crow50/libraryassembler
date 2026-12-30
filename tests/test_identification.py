"""Reading a file's own metadata and identifying it (#145, spec 4.8).

The ticket's tests: each branch of the rule has a test, a wanted media the upload matches is found, and nothing
identified automatically needed a guess. Files are built in the tests: an EPUB is a zip with a package document, and an
audiobook part is an ID3 tag written with mutagen.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import evidence as reading
from libraryassembler.ingestion import identify, service
from libraryassembler.ingestion.models import FileRole, ItemFile
from libraryassembler.library import fields, media as media_service
from libraryassembler.library.models import Media
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import history
from libraryassembler.provenance.recording import Actor, service as named_service
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

SAM = Acting(Actor.member(1, "Sam"), Role.MEMBER, Through.WEB, 1)
ADMIN = Acting(Actor.member(99, "Setup"), Role.ADMIN, Through.WEB, 99)  # not a member the page tests sign in as
KINGS_ISBN = "9780765326355"
WORDS_ISBN = "9780765326362"

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    {body}
  </metadata>
</package>"""
CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def opf(body: str) -> bytes:
    return OPF.format(body=body).encode()


def epub(title: str | None = "The Way of Kings", authors=("Brandon Sanderson",), *, isbn: str | None = None,
         extra: str = "") -> bytes:
    """A minimal EPUB: a zip whose container names a package document with these claims."""
    body = ""
    if title:
        body += f"<dc:title>{title}</dc:title>"
    for author in authors:
        body += f'<dc:creator opf:role="aut">{author}</dc:creator>'
    if isbn:
        body += f'<dc:identifier opf:scheme="ISBN">{isbn}</dc:identifier>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", CONTAINER)
        book.writestr("OEBPS/content.opf", opf(body + extra))
    return out.getvalue()


def mp3(tmp_path: Path, **frames: str) -> bytes:
    """An MP3 part with ID3 frames: ``mp3(tmp, TALB="Dune", TPE1="Frank Herbert")``."""
    from mutagen import id3

    path = tmp_path / "make.mp3"
    path.write_bytes(b"")
    tags = id3.ID3()
    for name, text in frames.items():
        tags.add(getattr(id3, name)(encoding=3, text=[text]))
    tags.save(path)
    return path.read_bytes()


def named(items: dict[str, bytes]):
    return [(name, io.BytesIO(data)) for name, data in items.items()]


@pytest.fixture
def library(make_ready_app, tmp_path):
    app = make_ready_app("identify")
    (tmp_path / "books").mkdir()
    (tmp_path / "audio").mkdir()
    session = get_session_factory(app)()
    with app.app_context():
        settings.change(session, ADMIN, {"books_root": str(tmp_path / "books"),
                                         "audiobooks_root": str(tmp_path / "audio")})
        session.commit()
    yield app, session, tmp_path
    session.rollback()
    session.close()


def bring(session, kind, files, who=SAM):
    arrival = service.receive_upload(session, who, kind, named(files))
    return arrival, identify.identify_arrival(session, who, arrival)


class _Refused:
    def __init__(self, code):
        self.code = code

    def __enter__(self):
        return self

    def __exit__(self, kind, error, tb):
        from libraryassembler.refusal import Refusal

        assert isinstance(error, Refusal) and error.code == self.code, repr(error)
        return True


# --- reading what the files say --------------------------------------------------------------------------------------


def test_a_package_document_gives_title_authors_identifiers_and_the_calibre_series():
    found = reading.parse_opf(opf("""
        <dc:title>  The Way
           of Kings </dc:title>
        <dc:creator opf:role="aut">Brandon Sanderson</dc:creator>
        <dc:creator opf:role="ill">An Illustrator</dc:creator>
        <dc:creator opf:role="nrt">Kate Reading</dc:creator>
        <dc:creator>Second Author</dc:creator>
        <dc:identifier opf:scheme="ISBN">0-7653-2635-3</dc:identifier>
        <dc:identifier>urn:isbn:9780765326355</dc:identifier>
        <dc:identifier opf:scheme="ASIN">b002v0qk4c</dc:identifier>
        <dc:identifier>urn:uuid:12345678-1234-1234-1234-123456789abc</dc:identifier>
        <dc:publisher>Tor</dc:publisher><dc:language>en</dc:language><dc:date>2010-08-31T00:00:00+00:00</dc:date>
        <meta name="calibre:series" content="The Stormlight Archive"/><meta name="calibre:series_index" content="1.0"/>
        """))

    assert found.title == "The Way of Kings"
    assert found.authors == ["Brandon Sanderson", "Second Author"] and found.narrators == ["Kate Reading"]
    assert found.isbns == [KINGS_ISBN] and found.asins == ["B002V0QK4C"]
    assert (found.publisher, found.language, found.year) == ("Tor", "en", 2010)
    assert (found.series, found.series_index) == ("The Stormlight Archive", 1.0)


@pytest.mark.parametrize("data", [b"", b"not xml", b"<package><metadata>", b"x" * (reading.MAX_XML_BYTES + 1)])
def test_a_package_document_that_cannot_be_read_says_nothing(data):
    found = reading.parse_opf(data)

    assert (found.title, found.authors, found.isbns) == (None, [], [])


def test_an_epub_is_read_through_its_container_and_a_broken_one_says_nothing(tmp_path):
    good, broken = tmp_path / "good.epub", tmp_path / "broken.epub"
    good.write_bytes(epub("Dune", ["Frank Herbert"], isbn="9780441013593"))
    broken.write_bytes(b"PK this is not a zip")

    found, empty = reading.read_epub(good), reading.read_epub(broken)

    assert (found.source, found.title, found.authors, found.isbns) == ("epub", "Dune", ["Frank Herbert"],
                                                                       ["9780441013593"])
    assert found.embedded and (empty.title, empty.embedded) == (None, False)
    assert reading.read_epub(tmp_path / "missing.epub").title is None


def test_mp4_atoms_map_to_title_author_narrator_asin_and_length():
    found = reading.from_mp4_tags({
        "\xa9nam": ["Dune"], "\xa9alb": ["Dune (album)"], "\xa9ART": ["Frank Herbert; Brian Herbert"],
        "\xa9nrt": ["Scott Brick"], "\xa9day": ["2007-01-01"], "----:com.apple.iTunes:ASIN": [b"B002V0QK4C"]}, 75600.4)

    assert found.title == "Dune" and found.authors == ["Frank Herbert", "Brian Herbert"]
    assert (found.narrators, found.asins, found.year, found.duration_seconds) == (
        ["Scott Brick"], ["B002V0QK4C"], 2007, 75600)
    assert reading.from_mp4_tags({"\xa9alb": ["Only an album"]}, None).title == "Only an album"


def test_id3_frames_use_the_album_as_the_book_and_the_artist_as_the_author(tmp_path):
    path = tmp_path / "part.mp3"
    path.write_bytes(mp3(tmp_path, TALB="Dune", TIT2="Chapter 1", TPE1="Frank Herbert", TPE2="Scott Brick"))

    found = reading.read_audio(path)

    assert (found.source, found.title, found.authors, found.narrators) == (
        "id3", "Dune", ["Frank Herbert"], ["Scott Brick"])
    assert reading.read_audio(tmp_path / "missing.mp3").title is None
    (tmp_path / "junk.m4b").write_bytes(b"not an mp4 at all")
    assert reading.read_audio(tmp_path / "junk.m4b").title is None


def test_a_loose_opf_beside_a_book_fills_what_the_book_does_not_say(tmp_path):
    (tmp_path / "Book").mkdir()
    (tmp_path / "Book" / "a.epub").write_bytes(epub(None, ()))
    (tmp_path / "Book" / "metadata.opf").write_bytes(opf(
        '<dc:title>From the sidecar</dc:title><dc:creator opf:role="aut">Side Car</dc:creator>'))
    files = [ItemFile(position=1, role=FileRole.PART.value, path="Book/a.epub", size=1, content_hash="a"),
             ItemFile(position=2, role=FileRole.EVIDENCE.value, path="Book/metadata.opf", size=1, content_hash="b")]

    found = reading.read_item(tmp_path, "a", files)

    assert (found.title, found.authors, found.source, found.name_title) == (
        "From the sidecar", ["Side Car"], "opf", "a")


# --- identification --------------------------------------------------------------------------------------------------


def test_a_new_book_whose_files_name_it_is_made_credited_to_ingestion_and_a_provider_may_still_refine_it(library):
    app, session, _ = library

    arrival, [decision] = bring(session, "book", {"Kings.epub": epub(isbn=KINGS_ISBN, extra=(
        '<meta name="calibre:series" content="The Stormlight Archive"/>'
        '<meta name="calibre:series_index" content="1"/>'))})

    item = arrival.items[0]
    media = decision.media
    assert decision.how == "new" and (item.state, item.media_id) == ("identified", media.id)
    assert (media.title, media.author_names, media.kind, media.wanted, media.unverified) == (
        "The Way of Kings", ["Brandon Sanderson"], "book", False, True)
    assert [(i.scheme, i.value) for i in media.identifiers] == [("isbn", KINGS_ISBN)]
    assert [(e.series.name, e.position) for e in media.series_memberships] == [("The Stormlight Archive", 1.0)]
    assert item.evidence["source"] == "epub" and item.evidence["title"] == "The Way of Kings"
    added = [entry for entry in history.media_history(session, media.id).items
             if entry.kind == ActivityKind.MEDIA_ADDED.value]
    assert [entry.by for entry in added] == ["ingestion"]
    assert history.field_origin(session, media.id, "title").current.origin == "library"
    assert fields.member_set(session, media, "title") is False
    assert fields.apply_provider_value(session, media.id, "description", "A provider's text.",
                                       named_service("Open Library"))
    identification = [e for e in history.media_history(session, media.id).items
                      if e.kind == ActivityKind.IDENTIFICATION.value]
    assert [entry.by for entry in identification] == ["Sam"]


def test_the_same_isbn_in_another_file_is_the_same_media_not_a_second_one(library):
    app, session, _ = library
    _, [first] = bring(session, "book", {"a.epub": epub(isbn=KINGS_ISBN)})

    _, [second] = bring(session, "book", {"b.epub": epub("A different title", ("Somebody",), isbn="0-7653-2635-3")})

    assert second.how == "identifier" and second.media.id == first.media.id
    assert session.scalar(select(func.count(Media.id))) == 1
    assert second.media.title == "The Way of Kings"  # what the held media says stands, not what the new file says


def test_the_same_kind_title_and_authors_written_differently_is_the_same_media(library):
    app, session, _ = library
    _, [first] = bring(session, "book", {"a.epub": epub("The Way of Kings", ("Brandon Sanderson",))})

    _, [second] = bring(session, "book", {"b.epub": epub("way of kings!", ("BRANDON  SANDERSON",))})

    assert second.how == "exact" and second.media.id == first.media.id


def test_last_first_authors_and_suffixes_normalise_for_matching():
    from libraryassembler.library.names import author_keys, strip_edition_tags, strip_series_prefix, title_parts

    assert author_keys(["Corey, James S. A."]) == author_keys(["James S. A. Corey"])
    assert author_keys(["James S.A. Corey"]) == author_keys(["James S. A. Corey"])
    assert author_keys(["Tolkien, J. R. R."]) == author_keys(["J. R. R. Tolkien"])
    assert author_keys(["King, Martin Luther, Jr."]) == author_keys(["Martin Luther King, Jr."])
    assert author_keys(["Sanderson, Brandon", "Jordan, Robert"]) == author_keys(["Robert Jordan", "Brandon Sanderson"])

    assert strip_edition_tags("Persepolis Rising (Unabridged)") == "Persepolis Rising"
    assert strip_edition_tags("Caliban's War (v5.0) [Retail]") == "Caliban's War"
    assert strip_series_prefix("The Expanse 09 - Leviathan Falls") == "Leviathan Falls"
    assert strip_series_prefix("The Expanse, Book 9 - Leviathan Falls") == "Leviathan Falls"
    assert strip_series_prefix("2001: A Space Odyssey") == "2001: A Space Odyssey"
    assert strip_series_prefix("2001 - A Space Odyssey") == "2001 - A Space Odyssey"
    assert strip_series_prefix("Dune - Messiah") == "Dune - Messiah"
    assert title_parts("Caliban's War: Book Two of the Expanse series") == (
        "caliban s war", "book two of the expanse series")
    assert title_parts("The Expanse 09 - Leviathan Falls") == ("leviathan falls", "")


def test_subtitled_epub_with_last_first_author_matches_wanted_media(library):
    app, session, _ = library
    wanted = media_service.create_media(session, SAM, kind="book", title="Caliban's war",
                                        authors="James S. A. Corey",
                                        identifier_pairs=[("isbn", "9780316129060")], wanted=True)

    _, [decision] = bring(session, "book", {"caliban.epub": epub(
        "Caliban's War: Book Two of the Expanse series", ("Corey, James S. A.",), isbn="9780748122974")})

    assert decision.how == "exact" and decision.media.id == wanted.id
    assert session.scalar(select(func.count(Media.id))) == 1
    assert {i.value for i in wanted.identifiers} == {"9780316129060", "9780748122974"}


def test_plain_title_file_matches_subtitled_existing_media(library):
    app, session, _ = library
    wanted = media_service.create_media(session, SAM, kind="book", title="Leviathan Falls: Expanse, Book 9",
                                        authors="James S. A. Corey", wanted=True)

    _, [decision] = bring(session, "book", {"lf.epub": epub("Leviathan Falls", ("James S. A. Corey",))})

    assert decision.how == "exact" and decision.media.id == wanted.id
    assert session.scalar(select(func.count(Media.id))) == 1


def test_audiobook_edition_tags_and_series_prefixes_match_wanted_audiobooks(library):
    app, session, tmp = library
    persepolis = media_service.create_media(session, SAM, kind="audiobook", title="Persepolis rising",
                                            authors="James S. A. Corey", wanted=True)
    leviathan = media_service.create_media(session, SAM, kind="audiobook", title="Leviathan Falls: Expanse, Book 9",
                                           authors="James S. A. Corey", wanted=True)

    _, [d1] = bring(session, "audiobook", {
        "Persepolis/01.mp3": mp3(tmp, TALB="Persepolis Rising (Unabridged)", TPE1="James S. A. Corey")})
    _, [d2] = bring(session, "audiobook", {
        "Leviathan/01.mp3": mp3(tmp, TALB="The Expanse 09 - Leviathan Falls", TPE1="James S.A. Corey")})

    assert d1.how == "exact" and d1.media.id == persepolis.id
    assert d2.how == "exact" and d2.media.id == leviathan.id
    assert session.scalar(select(func.count(Media.id))) == 2


def test_conflicting_subtitles_for_same_main_title_go_to_review_not_exact_match(library):
    app, session, _ = library
    vol1 = media_service.create_media(session, SAM, kind="book", title="History of Rome: Volume 1",
                                      authors="Mary Beard")

    arrival, [decision] = bring(session, "book", {
        "vol2.epub": epub("History of Rome: Volume 2", ("Mary Beard",))})

    assert decision.how == "review" and arrival.items[0].reason_code == "review_near_match"
    assert arrival.items[0].reason_details["media_id"] == vol1.id
    assert session.scalar(select(func.count(Media.id))) == 1


def test_cross_edition_isbn_matches_existing_media_through_open_library_work(library):
    from libraryassembler.metadata import service as metadata_service
    from libraryassembler.metadata.providers import ProviderUnavailable, Record

    app, session, _ = library
    wanted = media_service.create_media(session, SAM, kind="book", title="Caliban's war",
                                        authors="James S. A. Corey",
                                        identifier_pairs=[("isbn", "9780316129060")],
                                        work="openlibrary:OL16117275W", wanted=True)
    # An audiobook of the same work must not collide with a book arrival.
    media_service.create_media(session, SAM, kind="audiobook", title="Caliban's war",
                               authors="James S. A. Corey", work="openlibrary:OL16117275W", wanted=True)

    class FakeOL:
        name = "Open Library"
        setting = "open_library_enabled"
        takes = frozenset({"isbn", "search"})

        def __init__(self, fail: bool = False):
            self.fail = fail

        def lookup_isbn(self, isbn: str):
            if self.fail:
                raise ProviderUnavailable(self.name, "offline")
            if isbn == "9780748122974":
                return Record(provider=self.name, title="Caliban's War", authors=["James S. A. Corey"],
                              identifiers=[("openlibrary", "OL16117275W"), ("isbn", isbn)])
            return None

    app.extensions[metadata_service.EXTENSION_KEY] = [FakeOL()]
    with app.app_context():
        _, [decision] = bring(session, "book", {
            "uk.epub": epub("Completely Repackaged Title", ("Different Credit",), isbn="9780748122974")})

    assert decision.how == "identifier" and decision.media.id == wanted.id
    assert {i.value for i in wanted.identifiers} == {"9780316129060", "9780748122974"}
    assert session.scalar(select(func.count(Media.id))) == 2

    # Provider outage falls back cleanly to local rules instead of failing ingestion.
    app.extensions[metadata_service.EXTENSION_KEY] = [FakeOL(fail=True)]
    with app.app_context():
        _, [fallback] = bring(session, "book", {
            "other.epub": epub("Brand New Book", ("New Author",), isbn=WORDS_ISBN)})
    assert fallback.how == "new" and fallback.media.title == "Brand New Book"


def test_a_wanted_media_the_upload_matches_is_found_and_stays_wanted(library):
    app, session, _ = library
    wanted = media_service.create_media(session, SAM, kind="book", title="Dune", authors="Frank Herbert", wanted=True)

    _, [decision] = bring(session, "book", {"Dune.epub": epub("Dune", ("Frank Herbert",), isbn="9780441013593")})

    assert decision.how == "exact" and decision.media.id == wanted.id and wanted.wanted is True
    assert [(i.scheme, i.value) for i in wanted.identifiers] == [("isbn", "9780441013593")]  # it learned the ISBN


def test_the_same_title_by_other_authors_is_a_near_match_for_a_person_to_settle(library):
    app, session, _ = library
    held = media_service.create_media(session, SAM, kind="book", title="Dune", authors="Frank Herbert")

    arrival, [decision] = bring(session, "book", {"d.epub": epub("Dune", ("Somebody Else",))})

    item = arrival.items[0]
    assert decision.how == "review" and (item.state, item.reason_code) == ("in_review", "review_near_match")
    assert item.reason_details == {"label": "d", "title": "Dune", "media_id": held.id} and item.media_id is None
    assert session.scalar(select(func.count(Media.id))) == 1  # nothing was made, nothing merged


def test_identifiers_that_name_two_media_are_a_conflict_not_a_choice(library):
    app, session, _ = library
    bring(session, "book", {"a.epub": epub("One", ("A",), isbn=KINGS_ISBN)})
    bring(session, "book", {"b.epub": epub("Two", ("B",), isbn=WORDS_ISBN)})

    arrival, [decision] = bring(session, "book", {"c.epub": epub("Mixed", ("C",), extra=(
        f'<dc:identifier opf:scheme="ISBN">{KINGS_ISBN}</dc:identifier>'
        f'<dc:identifier opf:scheme="ISBN">{WORDS_ISBN}</dc:identifier>'))})

    assert arrival.items[0].reason_code == "review_conflicting_identifiers"
    assert {arrival.items[0].reason_details["first"], arrival.items[0].reason_details["second"]} == {"One", "Two"}
    assert session.scalar(select(func.count(Media.id))) == 2


@pytest.mark.parametrize("files", [
    {"Mystery.epub": epub(None, ())},  # no metadata at all: a file name is not enough to make a book up
    {"Mystery.epub": epub("Only a title", ())},  # a title and no authors is not enough either
    {"Mystery.epub": b"PK not a book"},
])
def test_a_file_that_says_nothing_useful_about_itself_goes_to_review_and_makes_no_media(library, files):
    app, session, _ = library

    arrival, [decision] = bring(session, "book", files)

    assert (arrival.items[0].state, arrival.items[0].reason_code) == ("in_review", "review_weak_evidence")
    assert "file name" in service.reason_sentence(arrival.items[0])
    assert session.scalar(select(func.count(Media.id))) == 0


def test_an_audiobook_in_parts_is_identified_from_its_tags_and_made_an_audiobook_media(library):
    app, session, tmp = library
    parts = {f"Dune/Part {n}.mp3": mp3(tmp, TALB="Dune", TIT2=f"Chapter {n}", TPE1="Frank Herbert") for n in (1, 2, 3)}

    arrival, [decision] = bring(session, "audiobook", parts)

    assert decision.how == "new" and decision.media.kind == "audiobook"
    assert (decision.media.title, decision.media.author_names) == ("Dune", ["Frank Herbert"])
    assert arrival.items[0].evidence["source"] == "id3" and len(arrival.items[0].files) == 3


def test_an_audiobook_does_not_take_the_isbn_of_its_book_and_is_not_refused_for_it(library):
    app, session, _ = library
    _, [book] = bring(session, "book", {"d.epub": epub("Dune", ("Frank Herbert",), isbn="9780441013593")})

    _, [audio] = bring(session, "audiobook", {"Dune.m4b": b"not tagged"})
    audio_files = {"Dune/1.mp3": b"x"}
    arrival = service.receive_upload(session, SAM, "audiobook", named(audio_files))
    item = arrival.items[0]
    item.evidence = None

    assert audio.how == "review"  # untagged: nothing to go on
    assert book.media.kind == "book"
    # An audiobook whose own tags carry the book's ISBN is its own media; the ISBN stays with the book.
    from libraryassembler.ingestion.evidence import Evidence

    original = identify.reading.read_item
    identify.reading.read_item = lambda *a, **k: Evidence(source="mp4", title="Dune", authors=["Frank Herbert"],
                                                          isbns=["9780441013593"])
    try:
        decision = identify.identify_item(session, SAM, item)
    finally:
        identify.reading.read_item = original
    assert decision.how == "new" and decision.media.kind == "audiobook" and decision.media.id != book.media.id
    assert decision.media.identifiers == [] and [i.value for i in book.media.identifiers] == ["9780441013593"]


def test_an_item_already_decided_is_not_decided_again(library):
    app, session, _ = library
    arrival, [first] = bring(session, "book", {"a.epub": epub()})
    activities = session.scalar(select(func.count(Media.id)))

    again = identify.identify_arrival(session, SAM, arrival)

    assert again == [] and session.scalar(select(func.count(Media.id))) == activities
    assert identify.identify_item(session, SAM, arrival.items[0]).media.id == first.media.id


def test_the_summary_says_how_many_were_identified_and_how_many_wait(library):
    app, session, _ = library
    arrival, decided = bring(session, "book", {"a.epub": epub(), "b.epub": b"junk"})

    assert identify.summary(2, arrival, decided) == "Received 2 files as 2 items. 1 identified. 1 needs a look."


# --- through the page ------------------------------------------------------------------------------------------------


def test_an_uploaded_epub_appears_in_the_library_and_the_activity_page_links_it(make_ready_app, tmp_path, add_member,
                                                                                sign_in, csrf_token):
    app = make_ready_app("page-identify")
    (tmp_path / "books").mkdir()
    session = get_session_factory(app)()
    with app.app_context():
        settings.change(session, ADMIN, {"books_root": str(tmp_path / "books")})
        session.commit()
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    sign_in(browser, "Sam")

    done = browser.post("/upload", data={"csrf_token": csrf_token(browser, "/upload"), "kind": "book",
                                         "files": [(io.BytesIO(epub()), "kings.epub")]},
                        content_type="multipart/form-data")
    activity = browser.get(done.headers["Location"]).get_data(as_text=True)
    library_page = browser.get("/").get_data(as_text=True)

    assert "Received 1 file as 1 item. 1 identified." in activity and "/media/1" in activity
    assert "The Way of Kings" in library_page and "Brandon Sanderson" in library_page
    media_page = browser.get("/media/1").get_data(as_text=True)
    assert "by ingestion" in media_page and "Identified</strong> by Sam" in media_page
