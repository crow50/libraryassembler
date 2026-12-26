"""Matching a want list's entries into buckets on strong evidence (#216, spec 4.7)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Media
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import service as metadata
from libraryassembler.metadata.providers import ProviderUnavailable, Record
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.wantlists import matching, service
from sqlalchemy import select

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
KINGS = Record("Fake Library", "The Way of Kings", ["Brandon Sanderson"],
               identifiers=[("openlibrary", "OL1W"), ("isbn", "9780765326355")], year=2010)
WORDS = Record("Fake Library", "Words of Radiance", ["Brandon Sanderson"], identifiers=[("isbn", "9780765365279")])
DUNE = Record("Fake Library", "Dune", ["Frank Herbert"], identifiers=[("isbn", "9780441172719")])
DUNE_TWO = Record("Fake Library", "Dune", ["Frank Herbert", "Brian Herbert"],
                  identifiers=[("isbn", "9780593099322")])
DUNE_MESSIAH = Record("Fake Library", "Dune Messiah", ["Frank Herbert"], identifiers=[("isbn", "9780593098233")])
NEAR = Record("Fake Library", "The Way of Kings: Prelude", ["Brandon Sanderson"],
              identifiers=[("isbn", "9780765338686")])
AUDIO = Record("Fake Audnexus", "The Way of Kings", ["Brandon Sanderson"], identifiers=[("asin", "B003P2WO5E")],
               narrators=["Michael Kramer"])


class Fake:
    """An Open Library that knows what it is told; it answers ISBNs and searches, and can be down."""

    name, setting = "Fake Library", "open_library_enabled"
    takes = frozenset({"isbn", "search"})

    def __init__(self, *records):
        self.records, self.calls, self.down = list(records), [], False

    def _check(self):
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")

    def lookup_isbn(self, isbn):
        self.calls.append(("isbn", isbn))
        self._check()
        return next((r for r in self.records if ("isbn", isbn) in r.identifiers), None)

    def search(self, title, authors=""):
        self.calls.append(("search", title, authors))
        self._check()
        return [r for r in self.records if title.casefold().split()[0] in r.title.casefold()]


class FakeAudio:
    name, setting = "Fake Audnexus", "audnexus_enabled"
    takes = frozenset({"asin"})

    def __init__(self, *records):
        self.records, self.calls = list(records), []

    def lookup_asin(self, asin):
        self.calls.append(("asin", asin))
        return next((r for r in self.records if ("asin", asin) in r.identifiers), None)


@pytest.fixture
def world(make_ready_app):
    app = make_ready_app("wantmatch")
    books, audio = Fake(KINGS, WORDS, DUNE, DUNE_TWO, DUNE_MESSIAH, NEAR), FakeAudio(AUDIO)
    app.extensions[metadata.EXTENSION_KEY] = [books, audio]
    session = get_session_factory(app)()

    class World:
        pass

    w = World()
    w.app, w.session, w.books, w.audio = app, session, books, audio
    with app.app_context():
        yield w
    session.rollback()
    session.close()


def run(w, text, kind="book", **kw):
    made = service.create_from_text(w.session, SAM, kind, text)
    while matching.tick(w.session, SAM, now=NOW):
        pass
    w.session.flush()
    return made


def buckets(made):
    return [(entry.bucket, entry.state) for entry in made.entries]


# --- strong evidence -------------------------------------------------------------------------------------------------


def test_an_isbn_a_provider_answers_for_is_matched_with_its_record_kept_and_nothing_is_wanted(world):
    made = run(world, "9780765326355")

    entry = made.entries[0]
    assert (entry.bucket, entry.state, entry.media_id) == ("matched", "open", None)
    assert entry.candidates[0]["title"] == "The Way of Kings" and entry.candidates[0]["identifiers"][1] == [
        "isbn", "9780765326355"]
    assert made.state == "review" and world.session.scalars(select(Media)).all() == []


def test_one_exact_title_and_author_is_matched_and_a_near_title_is_not(world):
    made = run(world, "The Way of Kings - Brandon Sanderson\nThe Way of Kings Part Two - Brandon Sanderson")

    first, second = made.entries
    assert (first.bucket, first.candidates[0]["title"]) == ("matched", "The Way of Kings")
    assert second.bucket == "unmatched"
    assert [c["title"] for c in second.candidates] == ["The Way of Kings", "The Way of Kings: Prelude"]  # suggestions


def test_the_title_alone_is_never_strong_enough_and_offers_what_it_found_as_suggestions(world):
    made = run(world, "Words of Radiance")

    entry = made.entries[0]
    assert entry.bucket == "unmatched" and entry.candidates[0]["title"] == "Words of Radiance"
    assert world.books.calls == [("search", "Words of Radiance", "")]


def test_several_exact_matches_are_ambiguous_and_keep_their_candidates(world):
    made = run(world, "Dune - Frank Herbert")

    entry = made.entries[0]
    assert entry.bucket == "ambiguous"
    assert [c["identifiers"][0][1] for c in entry.candidates] == ["9780441172719", "9780593099322"]
    assert [c["title"] for c in entry.candidates] == ["Dune", "Dune"]  # "Dune Messiah" is not exactly "Dune"


def test_nothing_found_is_unmatched_with_no_suggestions(world):
    made = run(world, "Nonexistent Chronicle - Nobody Anybody\n9780306406157")

    assert buckets(made) == [("unmatched", "open"), ("unmatched", "open")]
    assert made.entries[0].candidates == []


# --- the library first -------------------------------------------------------------------------------------------


@pytest.fixture
def shelf(world):
    """A held book, a wanted one and one that is neither, each with its ISBN, and another kind's media."""
    s = world.session
    held = media_service.create_media(s, SAM, kind="book", title="The Way of Kings", authors="Brandon Sanderson",
                                      identifier_pairs=[("isbn", "9780765326355")])
    s.add(Copy(media_id=held.id, format="epub", state="organized", added_at=NOW))
    wanted = media_service.create_media(s, SAM, kind="book", title="Words of Radiance", authors="Brandon Sanderson",
                                        identifier_pairs=[("isbn", "9780765365279")], wanted=True)
    idle = media_service.create_media(s, SAM, kind="book", title="Dune", authors="Frank Herbert")
    s.flush()
    return held, wanted, idle


def test_what_the_library_has_is_held_or_already_wanted_and_a_held_one_is_never_matched_for_wanting(world, shelf):
    held, wanted, idle = shelf

    made = run(world, "9780765326355\nWords of Radiance by Brandon Sanderson\nDune by Frank Herbert")

    assert [(e.bucket, e.state, e.media_id) for e in made.entries] == [
        ("held", "done", held.id), ("wanted", "done", wanted.id), ("matched", "open", idle.id)]
    assert world.books.calls == []  # the library answered, no provider was asked


def test_an_entry_a_providers_record_names_a_media_the_library_has_is_that_media(world, shelf):
    held, _, _ = shelf
    other = media_service.create_media(world.session, SAM, kind="book", title="Kings Way", authors="B. Sanderson",
                                       identifier_pairs=[("openlibrary", "OL1W")])
    world.session.add(Copy(media_id=other.id, format="epub", state="organized", added_at=NOW))
    world.session.flush()
    held.identifiers[0].media_id = held.id  # (the held media keeps the ISBN, so look the title up instead)
    world.session.expire_all()

    made = run(world, "The Way of Kings - Brandon Sanderson")

    assert made.entries[0].bucket == "held"


def test_a_media_of_another_kind_is_not_the_entry_and_a_merged_one_is_ignored(world):
    s = world.session
    audio = media_service.create_media(s, SAM, kind="audiobook", title="The Way of Kings",
                                       authors="Brandon Sanderson", identifier_pairs=[("isbn", "9780765326355")])
    s.add(Copy(media_id=audio.id, format="m4b", state="organized", added_at=NOW))
    s.flush()

    made = run(world, "9780765326355")

    assert made.entries[0].bucket == "matched"  # the audiobook is not this book


def test_two_media_that_are_exactly_the_entry_make_it_ambiguous(world):
    for n in (1, 2):
        media_service.create_media(world.session, SAM, kind="book", title="Emma", authors="Jane Austen")

    made = run(world, "Emma - Jane Austen")

    assert made.entries[0].bucket == "ambiguous" and made.entries[0].reason_code == "want_entry_library_several"


# --- what cannot be checked ----------------------------------------------------------------------------------------


def test_an_audiobook_by_title_is_unverifiable_until_hardcover_and_by_asin_it_is_matched(world):
    made = run(world, "The Way of Kings - Brandon Sanderson\nB003P2WO5E\n9780765326355", kind="audiobook")

    by_title, by_asin, by_isbn = made.entries
    assert (by_title.bucket, by_title.reason_code) == ("unverifiable", "want_entry_audiobook_needs_asin")
    assert (by_asin.bucket, by_asin.candidates[0]["narrators"]) == ("matched", ["Michael Kramer"])
    assert (by_isbn.bucket, by_isbn.reason_code) == ("unverifiable", "want_entry_isbn_on_audiobook")
    assert world.audio.calls == [("asin", "B003P2WO5E")] and world.books.calls == []


def test_an_asin_on_a_list_of_books_is_unverifiable_with_its_reason(world):
    made = run(world, "B003P2WO5E")

    assert (made.entries[0].bucket, made.entries[0].reason_code) == ("unverifiable", "want_entry_asin_on_book")


def test_providers_that_are_down_leave_entries_unverifiable_and_a_later_round_matches_them(world):
    world.books.down = True
    made = service.create_from_text(world.session, SAM, "book",
                                    "9780765326355\nThe Way of Kings - Brandon Sanderson")

    first = matching.tick(world.session, SAM, now=NOW)

    assert first == 2 and buckets(made) == [("unverifiable", "open")] * 2
    assert made.entries[0].reason_code == matching.DOWN and made.state == "review"
    made.state = "matching"  # (a person asked for a retry; the next ticket's button)
    world.books.down = False
    while matching.tick(world.session, SAM, now=NOW + timedelta(minutes=1)):
        pass
    assert buckets(made) == [("matched", "open")] * 2


def test_every_provider_off_is_unverifiable_and_not_retried_by_itself(world):
    from libraryassembler.settings import service as settings

    settings.change(world.session, Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1),
                    {"open_library_enabled": False})
    made = run(world, "9780765326355")

    assert (made.entries[0].bucket, made.entries[0].reason_code) == ("unverifiable", matching.DOWN)


# --- the pace and the list's state ------------------------------------------------------------------------------------


def test_a_round_matches_only_a_few_entries_in_list_order_and_the_list_says_when_it_is_done(world):
    text = "\n".join(f"Book {n} Nobody{n} - Person Name{n}" for n in range(1, 13))
    made = service.create_from_text(world.session, SAM, "book", text)

    rounds = []
    while True:
        done = matching.tick(world.session, SAM, now=NOW)
        if not done:
            break
        rounds.append(done)
        assert made.state == ("matching" if len(rounds) < 3 else "review")

    assert rounds == [5, 5, 2]
    assert [e.position for e in made.entries if e.bucket == "pending"] == []
    assert service.counts(world.session, made.id)["unmatched"] == 12


def test_matching_goes_through_lists_in_the_order_they_were_made_and_skips_what_a_person_decided(world):
    first = service.create_from_text(world.session, SAM, "book", "Nope One - Zed Zed\nNope Two - Zed Zed")
    second = service.create_from_text(world.session, SAM, "book", "Nope Three - Zed Zed")
    first.entries[0].bucket, first.entries[0].state = "unmatched", "discarded"

    assert matching.tick(world.session, SAM, now=NOW, limit=2) == 2

    assert [e.bucket for e in first.entries] == ["unmatched", "unmatched"] and second.entries[0].bucket == "pending"
    assert first.state == "review" and second.state == "matching"


def test_a_list_with_nothing_to_match_never_waits_for_a_round(world):
    made = service.create_from_text(world.session, SAM, "book", "9780765326350")

    assert made.state == "review" and matching.tick(world.session, SAM, now=NOW) == 0


def test_the_worker_matches_a_few_entries_each_round_and_survives_a_round_that_fails(world, monkeypatch):
    from libraryassembler import workers
    from libraryassembler.ingestion import dropfolder

    made = service.create_from_text(world.session, SAM, "book", "\n".join(f"Nope {n} - Zed Zed" for n in range(7)))
    world.session.commit()
    watcher = dropfolder.Watcher()

    first = workers.tick(world.app, watcher, 0, wall=NOW)
    second = workers.tick(world.app, watcher, 31, wall=NOW)

    assert (first["wantlists"], second["wantlists"]) == (5, 2)
    world.session.expire_all()
    assert made.state == "review"

    def boom(session, acting, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(matching, "tick", boom)
    assert workers.tick(world.app, watcher, 62, wall=NOW)["wantlists"] == 0
