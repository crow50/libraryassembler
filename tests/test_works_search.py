"""Works and series from a provider (#228, the reworked add flow): free-text search for works with their series and
place, a series listed whole, and the cache and outage rules around them. The shapes are Open Library's search.json
answers (checked live on 2026-12-26); the titles are invented. No test touches the network."""
from __future__ import annotations

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import openlibrary, service
from libraryassembler.metadata.providers import ProviderUnavailable, Record
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)


def doc(title, place=None, series="The Lantern Wars", key="OL900L", work="OL1W", authors=("Ada Quill",), **more):
    found = {"key": f"/works/{work}", "title": title, "author_name": list(authors), "first_publish_year": 2010,
             "edition_count": 12, "isbn": ["9780765326355"]}
    if place is not None:
        found.update(series_name=[series], series_position=[str(place)], series_key=[key])
    found.update(more)
    return found


LANTERN = [doc("Lantern Hill", 1, work="OL1W"), doc("Lantern Fall", 3, work="OL3W"),
           doc("Lantern Rise", 2, work="OL2W")]


def ol(answers):
    asked: list[str] = []

    def fetch(url):
        asked.append(url)
        for start, answer in answers.items():
            if url.startswith(openlibrary.BASE + start):
                return answer
        raise AssertionError(f"unexpected request {url}")

    return openlibrary.OpenLibrary(fetch), asked


def test_a_work_says_which_series_it_is_in_and_at_what_place():
    provider, asked = ol({"/search.json": {"docs": LANTERN[:1] + [doc("Standalone Tale", work="OL9W")]}})

    first, alone = provider.works("lantern")

    assert (first.series, first.series_position, first.series_key) == ("The Lantern Wars", 1.0, "OL900L")
    assert first.work == "OL1W" and first.edition_count == 12
    assert (alone.series, alone.series_position, alone.series_key) == (None, None, None)
    fields = asked[0].split("fields=")[1]
    assert "q=lantern" in asked[0] and "series_key" in fields and "editions" not in fields


def test_a_place_that_is_not_a_number_is_left_out_and_a_malformed_key_is_ignored():
    provider, _ = ol({"/search.json": {"docs": [
        doc("Odd One", "one-three", work="OL4W"), doc("Bad Key", 1, key="nonsense", work="OL5W")]}})

    odd, bad = provider.works("odd")

    assert odd.series == "The Lantern Wars" and odd.series_position is None and odd.series_key == "OL900L"
    assert bad.series_key is None


def test_a_series_lists_every_work_in_reading_order_and_only_that_series():
    provider, asked = ol({"/search.json": {"docs": LANTERN + [doc("Elsewhere", 1, key="OL1L", work="OL8W"),
                                                              doc("Unplaced", "x", work="OL7W")]}})

    records = provider.series_works("ol900l")

    assert [record.title for record in records] == ["Lantern Hill", "Lantern Rise", "Lantern Fall", "Unplaced"]
    assert "q=series_key%3AOL900L" in asked[0]


def test_a_series_key_that_is_not_one_asks_nothing():
    provider, asked = ol({})

    assert provider.series_works("not a key") == [] and provider.works("   ") == [] and asked == []


@pytest.mark.parametrize("answer", [None, [], {"docs": "no"}])
def test_a_works_answer_the_library_cannot_read_is_an_outage(answer):
    provider, _ = ol({"/search.json": answer})

    with pytest.raises(ProviderUnavailable, match="does not understand"):
        provider.works("x")


# --- the service: the cache, an outage, a provider that cannot list series ---------------------------------


class Lister:
    """A provider that lists works and series and counts how often it is asked."""

    name = "Fake Library"
    setting = "open_library_enabled"
    takes = frozenset({"isbn", "search"})

    def __init__(self):
        self.calls, self.down = [], False
        self.series = [Record(provider=self.name, title="Lantern Hill", series="The Lantern Wars", series_position=1.0,
                              series_key="OL900L", identifiers=[("openlibrary", "OL1W")])]

    def lookup_isbn(self, isbn):
        return None

    def lookup_asin(self, asin):
        return None

    def search(self, title="", authors=""):
        self.calls.append(("search", title))
        return [Record(provider=self.name, title="Plain Search")]

    def works(self, text):
        self.calls.append(("works", text))
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return self.series

    def series_works(self, key):
        self.calls.append(("series", key))
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return self.series


@pytest.fixture
def lister():
    return Lister()


@pytest.fixture
def library(make_ready_app, lister):
    app = make_ready_app("works")
    app.extensions[service.EXTENSION_KEY] = [lister]
    with app.app_context():
        session = get_session_factory(app)()
        yield session
        session.rollback()
        session.close()


def test_works_and_series_are_asked_once_and_then_answered_from_the_cache(library, lister):
    first = service.find_works(library, SAM, "  Lantern  Hill ")
    again = service.find_works(library, SAM, "lantern hill")
    series = service.find_series(library, SAM, "ol900l")
    series_again = service.find_series(library, SAM, "OL900L")

    assert not first.from_cache and again.from_cache and not series.from_cache and series_again.from_cache
    assert [call[0] for call in lister.calls] == ["works", "series"]
    assert again.records[0].series_key == "OL900L"  # the series fields survive the cache


def test_a_refresh_asks_again(library, lister):
    service.find_works(library, SAM, "lantern")
    service.find_works(library, SAM, "lantern", refresh=True)

    assert [call[0] for call in lister.calls] == ["works", "works"]


def test_an_outage_raises_and_changes_nothing(library, lister):
    lister.down = True

    with pytest.raises(ProviderUnavailable):
        service.find_works(library, SAM, "lantern")
    with pytest.raises(ProviderUnavailable):
        service.find_series(library, SAM, "OL900L")
    lister.down = False

    assert not service.find_works(library, SAM, "lantern").from_cache  # nothing was cached by the failures


def test_a_blank_search_is_refused_and_a_provider_that_cannot_search_by_text_is_asked_by_title(library, lister):
    with pytest.raises(Refusal) as refusal:
        service.find_works(library, SAM, "   ")
    assert refusal.value.code == "lookup_empty"

    lister.works = None  # a provider with no free-text search
    found = service.find_works(library, SAM, "Plain")

    assert [record.title for record in found.records] == ["Plain Search"] and lister.calls == [("search", "Plain")]


def test_a_series_is_empty_when_no_provider_lists_series(library, lister):
    lister.series_works = None

    found = service.find_series(library, SAM, "OL900L")

    assert found.records == [] and found.from_cache and lister.calls == []
