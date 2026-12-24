"""The Audnexus provider: audiobooks by ASIN (#163, spec 4.4).

Audnexus is given a fake ``fetch`` that answers with the shape the real service returned when this was written
(one live call is in the PR description); no test touches the network.
"""
from __future__ import annotations

import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.library import media as media_service, series as series_service
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import audnexus, service
from libraryassembler.metadata.openlibrary import OpenLibrary
from libraryassembler.metadata.providers import ProviderUnavailable, Record
from libraryassembler.provenance import history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
ASIN = "B002V0QK4C"
T0 = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)

BOOK = {
    "asin": ASIN, "title": "Wizard's First Rule", "subtitle": "Sword of Truth, Book 1",
    "authors": [{"asin": "B000APZOQA", "name": "Terry Goodkind"}, {"name": "  "}],
    "narrators": [{"name": "Sam Tsoutsouvas"}], "releaseDate": "2008-10-15T00:00:00.000Z",
    "publisherName": "Brilliance Audio", "language": "english", "runtimeLengthMin": 2046,
    "seriesPrimary": {"asin": "B005NB27MK", "name": "Sword of Truth", "position": "1"}, "seriesSecondary": None,
    "isbn": "9781423377962", "formatType": "unabridged",
    "description": "The masterpiece that started the epic.",
    "summary": "<p><b>The masterpiece</b> that started it.</p>",
}


def fake(answers: dict | None = None):
    asked: list[str] = []
    table = {f"{audnexus.BASE}/books/{ASIN}": BOOK, **(answers or {})}

    def fetch(url):
        asked.append(url)
        return table.get(url)

    return Audnexus(fetch), asked


Audnexus = audnexus.Audnexus


# --- reading Audnexus's answer ---------------------------------------------------------------------------------------


def test_a_book_gives_title_authors_narrators_length_publisher_year_isbn_and_the_series():
    provider, asked = fake()

    record = provider.lookup_asin(ASIN)

    assert asked == ["https://api.audnex.us/books/B002V0QK4C"]
    assert record.provider == "Audnexus" and record.title == "Wizard's First Rule"  # the subtitle is the series blurb
    assert record.authors == ["Terry Goodkind"] and record.narrators == ["Sam Tsoutsouvas"]
    assert (record.year, record.publisher, record.runtime_seconds) == (2008, "Brilliance Audio", 2046 * 60)
    assert record.identifiers == [("asin", ASIN), ("isbn", "9781423377962")] and record.asin == ASIN
    assert (record.series, record.series_position, record.series_asin) == ("Sword of Truth", 1.0, "B005NB27MK")
    assert record.description == "The masterpiece that started the epic."


def test_the_summary_is_used_with_its_tags_removed_when_there_is_no_description():
    provider, _ = fake({f"{audnexus.BASE}/books/{ASIN}": {**BOOK, "description": None}})

    assert provider.lookup_asin(ASIN).description == "The masterpiece that started it."


def test_missing_and_odd_parts_are_left_out_not_a_crash():
    sparse = {"asin": ASIN, "title": "Bare", "seriesPrimary": {"name": "S", "position": "two"}, "isbn": "not-an-isbn",
              "runtimeLengthMin": 0, "releaseDate": "unknown"}
    provider, _ = fake({f"{audnexus.BASE}/books/{ASIN}": sparse})

    record = provider.lookup_asin(ASIN)

    assert (record.title, record.authors, record.narrators, record.year, record.runtime_seconds) == (
        "Bare", [], [], None, None)
    assert record.identifiers == [("asin", ASIN)] and (record.series, record.series_position) == ("S", None)


def test_an_unknown_asin_is_none_and_an_answer_with_no_title_is_nothing():
    provider, _ = fake({f"{audnexus.BASE}/books/B000000000": None,
                        f"{audnexus.BASE}/books/B000000001": {"asin": "B000000001"}})

    assert provider.lookup_asin("B000000000") is None and provider.lookup_asin("B000000001") is None


def test_an_answer_the_library_cannot_read_is_an_outage():
    provider, _ = fake({f"{audnexus.BASE}/books/{ASIN}": ["not", "an", "object"]})

    with pytest.raises(ProviderUnavailable, match="Audnexus did not answer"):
        provider.lookup_asin(ASIN)


def test_audnexus_cannot_search_and_does_not_take_isbns():
    provider, asked = fake()

    assert provider.search("anything", "anyone") == [] and provider.lookup_isbn("9781423377962") is None
    assert asked == []
    assert OpenLibrary(lambda url: None).lookup_asin(ASIN) is None


@pytest.mark.parametrize("url", ["https://openlibrary.org/books/x", "http://api.audnex.us/books/x",
                                 "https://api.audnex.us.evil.example/books/x", "file:///etc/passwd"])
def test_the_real_fetch_refuses_any_address_that_is_not_audnexus(monkeypatch, url):
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: pytest.fail("asked the network"))

    with pytest.raises(ValueError, match="not an Audnexus address"):
        audnexus.http_fetch("LibraryAssembler/x")(url)


# --- looking up and refreshing ---------------------------------------------------------------------------------------


@pytest.fixture
def library(make_ready_app):
    app = make_ready_app("audnexus")
    provider, asked = fake()
    app.extensions[service.EXTENSION_KEY] = [OpenLibrary(lambda url: pytest.fail("Open Library was asked")), provider]
    with app.app_context():
        session = get_session_factory(app)()
        yield app, session, asked
        session.rollback()
        session.close()


def audiobook(session, **kwargs):
    return media_service.create_media(session, SAM, kind="audiobook", title=kwargs.pop("title", "Wizards First Rule"),
                                      identifier_pairs=kwargs.pop("identifier_pairs", [("asin", ASIN)]), **kwargs)


def test_a_lookup_by_asin_asks_audnexus_once_and_then_answers_from_the_cache(library):
    app, session, asked = library

    first = service.find(session, SAM, asin="b002v0qk4c", now=T0)
    second = service.find(session, SAM, asin=ASIN, now=T0 + timedelta(days=89))

    assert first.records == second.records and first.records[0].title == "Wizard's First Rule"
    assert (first.from_cache, second.from_cache) == (False, True) and len(asked) == 1


def test_an_invalid_asin_is_refused_before_anyone_is_asked_and_the_switch_turns_audnexus_off(library):
    app, session, asked = library

    with pytest.raises(Refusal) as bad:
        service.find(session, SAM, asin="nope")
    assert bad.value.code == "identifier_invalid" and asked == []
    settings.change(session, ADMIN, {"audnexus_enabled": False, "open_library_enabled": False})
    with pytest.raises(Refusal) as off:
        service.find(session, SAM, asin=ASIN)
    assert off.value.code == "metadata_providers_off" and asked == []


def test_an_audiobook_is_checked_by_its_asin_and_filled_in_without_touching_what_a_member_set(library):
    app, session, asked = library
    media = audiobook(session, authors="")  # the member typed the title; the authors were left empty

    done = service.refresh_media(session, SAM, media.id)

    assert (done.provider, done.applied, done.kept) == ("Audnexus", ["authors", "description", "series"], ["title"])
    assert (media.title, media.author_names) == ("Wizards First Rule", ["Terry Goodkind"])
    assert media.description == "The masterpiece that started the epic." and media.unverified is False
    assert asked == ["https://api.audnex.us/books/B002V0QK4C"]
    assert history.field_origin(session, media.id, "authors").current.source.name == "Audnexus"
    assert {(i.scheme, i.value) for i in media.identifiers} == {("asin", ASIN), ("isbn", "9781423377962")}
    assert "Left as you set them: title." in done.say()


def test_the_series_is_linked_by_audnexus_s_own_id_and_found_again_for_the_next_book(library):
    app, session, asked = library
    first = audiobook(session)
    service.refresh_media(session, SAM, first.id)
    [entry] = first.series_memberships
    assert (entry.series.name, entry.position, entry.series.audnexus_asin, entry.is_primary) == (
        "Sword of Truth", 1.0, "B005NB27MK", True)

    second = audiobook(session, title="Stone of Tears", identifier_pairs=[("asin", "B002V0QK4D")])
    other = {**BOOK, "asin": "B002V0QK4D", "title": "Stone of Tears", "isbn": None,
             "seriesPrimary": {"asin": "B005NB27MK", "name": "Sword of Truth Series", "position": "2"}}
    app.extensions[service.EXTENSION_KEY][1] = Audnexus(
        lambda url: other if url.endswith("B002V0QK4D") else BOOK)
    service.refresh_media(session, SAM, second.id)

    assert second.series_memberships[0].series_id == entry.series_id  # the same series, whatever its name there
    assert second.series_memberships[0].position == 2.0


def test_a_series_a_member_chose_is_never_replaced_by_a_provider(library):
    app, session, asked = library
    media = audiobook(session)
    series_service.link(session, SAM, media.id, "My own name for it", position=9)

    done = service.refresh_media(session, SAM, media.id)

    assert "series" not in done.applied and [e.series.name for e in media.series_memberships] == ["My own name for it"]


def test_a_book_with_both_identifiers_is_looked_up_by_isbn_and_an_audiobook_with_both_by_asin(library):
    app, session, asked = library
    app.extensions[service.EXTENSION_KEY][0] = OpenLibrary(lambda url: {"docs": []})
    both = [("asin", ASIN), ("isbn", "9781423377962")]
    audio = media_service.create_media(session, SAM, kind="audiobook", title="A", identifier_pairs=both)

    service.refresh_media(session, SAM, audio.id)

    assert asked == ["https://api.audnex.us/books/B002V0QK4C"]
    book = media_service.create_media(session, SAM, kind="book", title="B",
                                      identifier_pairs=[("isbn", "9780765326355"), ("asin", "B000000009")])
    done = service.refresh_media(session, SAM, book.id)
    assert done.found is False and len(asked) == 1  # Open Library was asked for the ISBN; Audnexus was not


def test_a_media_with_neither_identifier_is_refused_in_words_that_name_both(library):
    app, session, _ = library
    bare = media_service.create_media(session, SAM, kind="audiobook", title="Bare")

    with pytest.raises(Refusal) as refused:
        service.refresh_media(session, SAM, bare.id)

    assert refused.value.code == "media_no_isbn" and "has no ISBN or ASIN" in refused.value.detail


def test_an_audnexus_outage_changes_nothing_and_does_not_cache(library):
    app, session, asked = library
    app.extensions[service.EXTENSION_KEY][1] = Audnexus(lambda url: (_ for _ in ()).throw(
        ProviderUnavailable("Audnexus", "it is down")))
    media = audiobook(session)

    with pytest.raises(ProviderUnavailable):
        service.refresh_media(session, SAM, media.id)

    assert media.unverified is True and media.series_memberships == [] and media.description is None


def test_the_cache_holds_the_new_fields_and_an_old_row_without_them_still_reads():
    record = Record.from_json({"provider": "Open Library", "title": "Old", "authors": ["A"],
                               "identifiers": [["isbn", "9780306406157"]]})

    assert record.narrators == [] and record.runtime_seconds is None and record.series is None
    assert Record.from_json(audnexus._record(BOOK).to_json()) == audnexus._record(BOOK)
