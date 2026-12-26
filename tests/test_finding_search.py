"""The Add page's search (#229): works grouped by series, one ISBN each, a state for each format, collections kept
apart, an ISBN or an ASIN typed alone, a provider down. A fake provider knows a small invented world and counts what
it is asked; the API answers the same groups."""
from __future__ import annotations

import pytest
from libraryassembler.finding import search as finding
from libraryassembler.library import media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import service
from libraryassembler.metadata.providers import ProviderUnavailable, Record
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal

from test_recycle import house, library  # noqa: F401  (fixtures: the household, signed in, with API keys)

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
ADA = "Ada Quill"
KEY = "OL900L"


def work(title, place=None, work_id="OL1W", authors=(ADA,), isbns=("9780765326355",), edition_count=10, **more):
    series = {"series": "The Lantern Wars", "series_position": float(place), "series_key": KEY} if place else {}
    return Record(provider="Fake Library", title=title, authors=list(authors),
                  identifiers=[("openlibrary", work_id)] + [("isbn", value) for value in isbns], year=2010,
                  edition_count=edition_count, **series, **more)


HILL = work("Lantern Hill", 1, "OL1W", isbns=("9780765326355", "9780575099036"))
RISE = work("Lantern Rise", 2, "OL2W", isbns=("9780765350374",))
FALL = work("Lantern Fall", 3, "OL3W", isbns=("9780765343635",))
ALONE = work("Lantern Standalone", None, "OL9W", isbns=("9780316769488",))
BOXED = work("The Lantern Wars Boxed Set: Hill, Rise, Fall", None, "OL8W", isbns=("9780316769174",))
COMMAS = work("Lantern Hill, Lantern Rise, Lantern Fall", None, "OL7W", isbns=("9780316769175",))
# Open Library has untagged duplicates of a book that is in a series:
DUPLICATE = work("Lantern Hill", None, "OL6W", authors=(), isbns=())


class World:
    """A provider that knows these works and series and says what it was asked."""

    name = "Fake Library"
    setting = "open_library_enabled"
    takes = frozenset({"isbn", "search", "asin"})

    def __init__(self):
        self.down_series = self.down = False
        self.found = [HILL, ALONE, BOXED, COMMAS, DUPLICATE]
        self.series = [FALL, HILL, RISE]
        self.asked: list[tuple] = []

    def lookup_isbn(self, isbn):
        self.asked.append(("isbn", isbn))
        return next((record for record in [HILL, RISE, FALL, ALONE] if ("isbn", isbn) in record.identifiers), None)

    def lookup_asin(self, asin):
        self.asked.append(("asin", asin))
        return Record(provider="Audnexus", title="Spoken Lantern", authors=[ADA], identifiers=[("asin", asin)],
                      narrators=["Sam Reader"])

    def search(self, title="", authors=""):
        return self.found

    def works(self, text):
        self.asked.append(("works", text))
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return self.found

    def series_works(self, key):
        self.asked.append(("series", key))
        if self.down_series:
            raise ProviderUnavailable(self.name, "it is down")
        return self.series


@pytest.fixture
def world():
    return World()


@pytest.fixture
def desk(library, world):  # noqa: F811
    app, session, tmp = library
    app.extensions[service.EXTENSION_KEY] = [world]
    with app.app_context():
        yield session, app


def titles(hits):
    return [hit.title for hit in hits]


# --- grouping -----------------------------------------------------------------------------------------------------


def test_a_series_is_listed_whole_in_reading_order_with_the_rest_after_and_collections_apart(desk, world):
    session, _ = desk

    found = finding.search(session, SAM, "lantern")

    [group] = found.groups
    assert (group.name, group.key, group.authors, group.whole) == ("The Lantern Wars", KEY, [ADA], True)
    assert titles(group.hits) == ["Lantern Hill", "Lantern Rise", "Lantern Fall"]
    assert group.found == {"openlibrary:OL1W"}
    assert titles(found.works) == ["Lantern Standalone"]  # the untagged duplicate of Hill is not a second book
    assert titles(found.collections) == ["The Lantern Wars Boxed Set: Hill, Rise, Fall",
                                         "Lantern Hill, Lantern Rise, Lantern Fall"]
    assert [call[0] for call in world.asked] == ["works", "series"] and found.notes == []


def test_a_work_carries_one_isbn_the_lowest_and_its_work_id(desk):
    session, _ = desk

    [group] = finding.search(session, SAM, "lantern").groups

    hill = group.hits[0]
    assert (hill.work, hill.isbn) == ("openlibrary:OL1W", "9780575099036")  # lowest of its two
    assert hill.formats == ("book", "audiobook")


def test_the_series_hits_the_list_lacks_are_added_and_a_list_that_cannot_be_had_says_so(desk, world):
    session, _ = desk
    world.series = [HILL]  # the provider's list is short: Rise matched the search but is not in it
    world.found = [HILL, RISE]

    [group] = finding.search(session, SAM, "lantern").groups
    assert titles(group.hits) == ["Lantern Hill", "Lantern Rise"]

    world.down_series = True
    found = finding.search(session, SAM, "lantern again", refresh=True)
    assert [group.whole for group in found.groups] == [False]
    assert titles(found.groups[0].hits) == ["Lantern Hill", "Lantern Rise"]
    assert "could not be listed whole" in found.notes[0]


def test_with_no_series_data_the_results_are_a_flat_list_and_say_why(desk, world):
    session, _ = desk
    world.found = [work("Lantern Standalone", None, "OL9W"), work("Another Tale", None, "OL10W", isbns=())]
    del World.series_works  # no provider that lists series
    try:
        found = finding.search(session, SAM, "lantern tale")
    finally:
        World.series_works = lambda self, key: self.series

    assert found.groups == [] and titles(found.works) == ["Lantern Standalone", "Another Tale"]
    assert "not grouped" in found.notes[0]


def test_a_result_with_no_author_is_left_out_because_no_release_could_be_matched_to_it(desk, world):
    session, _ = desk
    world.found = [work("Nameless Tale", None, "OL30W", authors=(), isbns=()), ALONE]

    found = finding.search(session, SAM, "lantern tale")

    assert titles(found.works) == ["Lantern Standalone"]


def test_a_result_that_only_mentions_the_typed_word_somewhere_is_left_out(desk, world):
    session, _ = desk
    padding = work("Peril at End House", None, "OL40W", authors=("Agatha Christie",), isbns=())
    world.found = [HILL, ALONE, padding]

    found = finding.search(session, SAM, "hill")  # a word of one title
    assert [group.name for group in found.groups] == ["The Lantern Wars"] and found.works == []

    by_author = finding.search(session, SAM, "ada quill")  # the author is a typed word too
    assert titles(by_author.works) == ["Lantern Standalone"] and by_author.groups

    misspelt = finding.search(session, SAM, "lanturn")  # nothing matches: the results are shown as they are
    assert titles(misspelt.works) == ["Lantern Standalone", "Peril at End House"]


def test_two_works_with_one_title_by_different_authors_are_two_rows(desk, world):
    session, _ = desk
    world.found = [work("Dune Tale", None, "OL20W", authors=("Frank Herbert",)),
                   work("Dune Tale", None, "OL21W", authors=("Brian Herbert",), isbns=())]

    found = finding.search(session, SAM, "dune")

    assert [hit.authors for hit in found.works] == [["Frank Herbert"], ["Brian Herbert"]]


# --- states -------------------------------------------------------------------------------------------------------


def test_each_format_says_whether_the_library_has_it_wants_it_or_holds_it(desk):
    session, _ = desk
    wanted_book = media_service.create_media(session, SAM, kind="book", title="Lantern Rise", authors=[ADA],
                                             wanted=True)
    idle_audio = media_service.create_media(session, SAM, kind="audiobook", title="Lantern Hill", authors=[ADA])
    media_service.create_media(session, SAM, kind="book", title="Lantern Fall", authors=[ADA],
                               identifier_pairs=[("isbn", "9780765343635")])  # found by its ISBN, not its title
    session.commit()

    [group] = finding.search(session, SAM, "lantern").groups

    hill, rise, fall = group.hits
    assert (hill.ebook.code, hill.audiobook.code, hill.audiobook.media_id) == ("absent", "idle", idle_audio.id)
    assert (rise.ebook.code, rise.ebook.media_id, rise.audiobook.code) == ("waiting", wanted_book.id, "absent")
    assert rise.ebook.wanted and not rise.ebook.held
    assert (fall.ebook.code, fall.ebook.label) == ("idle", "not wanted") and fall.ebook.media_id
    assert group.count("book") == (0, 1)


def test_an_audiobook_is_never_found_by_an_ebooks_isbn(desk):
    session, _ = desk
    media_service.create_media(session, SAM, kind="audiobook", title="Other Name", authors=["Someone"],
                               identifier_pairs=[("isbn", "9780575099036")])
    session.commit()

    [group] = finding.search(session, SAM, "lantern").groups

    assert group.hits[0].audiobook.code == "absent" and group.hits[0].ebook.code == "absent"


# --- what was typed -----------------------------------------------------------------------------------------------


def test_an_isbn_typed_alone_finds_that_work_and_an_asin_one_audiobook(desk, world):
    session, _ = desk

    by_isbn = finding.search(session, SAM, "978-0-7653-5037-4")
    by_asin = finding.search(session, SAM, "b0036ej8gy")

    [group] = by_isbn.groups  # its work is in a series, shown whole, with the work typed marked as found
    assert by_isbn.typed is finding.Typed.ISBN and group.found == {"openlibrary:OL2W"} and len(group.hits) == 3
    assert by_asin.typed is finding.Typed.ASIN and titles(by_asin.works) == ["Spoken Lantern"]
    spoken = by_asin.works[0]
    assert spoken.formats == ("audiobook",) and spoken.work is None and spoken.asin == "B0036EJ8GY"
    assert ("isbn", "9780765350374") in world.asked and ("asin", "B0036EJ8GY") in world.asked


def test_a_blank_box_is_refused_and_a_provider_that_is_down_raises(desk, world):
    session, _ = desk
    with pytest.raises(Refusal) as refusal:
        finding.search(session, SAM, "   ")
    assert refusal.value.code == "lookup_empty"

    world.down = True
    with pytest.raises(ProviderUnavailable):
        finding.search(session, SAM, "lantern")


def test_titles_are_classified_as_collections_and_cut_before_their_subtitle():
    assert all(finding.is_collection(title) for title in (
        "Dune (Books 1-6)", "The Expanse Boxed Set", "Complete Sherlock Holmes", "The Lord of the Rings Trilogy",
        "A, B, C"))
    assert not any(finding.is_collection(title) for title in (
        "Leviathan Wakes", "The Trilogy of Fire", "Boxed In", "Dune Messiah"))
    assert finding.main_title("Leviathan Wakes: A Novel") == "Leviathan Wakes"
    assert finding.main_title("Dune") == "Dune"


# --- the API ------------------------------------------------------------------------------------------------------


def test_the_api_answers_the_same_groups_to_a_read_only_key(house, world, library):  # noqa: F811
    app, session, _ = library
    _, clients, tmp, writer, reader = house
    app.extensions[service.EXTENSION_KEY] = [world]
    with app.app_context():
        media_service.create_media(session, SAM, kind="book", title="Lantern Rise", authors=[ADA], wanted=True)
        session.commit()

    answer = app.test_client().get("/api/v1/works?q=lantern", headers={"Authorization": f"Bearer {reader}"})

    assert answer.status_code == 200
    body = answer.get_json()
    assert body["typed"] == "text" and [group["name"] for group in body["series"]] == ["The Lantern Wars"]
    books = body["series"][0]["works"]
    assert [one["title"] for one in books] == ["Lantern Hill", "Lantern Rise", "Lantern Fall"]
    assert books[1]["ebook"]["state"] == "waiting" and books[1]["ebook"]["media_id"]
    assert books[0]["isbn"] == "9780575099036" and books[0]["work"] == "openlibrary:OL1W"
    assert [one["title"] for one in body["collections"]] == ["The Lantern Wars Boxed Set: Hill, Rise, Fall",
                                                             "Lantern Hill, Lantern Rise, Lantern Fall"]
    blank = app.test_client().get("/api/v1/works?q=%20", headers={"Authorization": f"Bearer {reader}"})
    assert blank.get_json()["reason"] == "lookup_empty"
    assert app.test_client().get("/api/v1/works?q=x").status_code == 401
