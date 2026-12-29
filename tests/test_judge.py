"""Judging, choosing and blocklisting releases (#202, spec 4.6, section 7).

The names are invented to follow the patterns real ones do; none is a name the household has searched for. The rule
under test is the conservative one the spec asks for until the household's own sample exists: title as a whole run of
words plus an author's surname, nothing beside the title that could make it another book, ambiguous names skipped.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.library.kinds import MediaKind
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Entity
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval import connections, judge
from libraryassembler.retrieval.indexers import Candidate
from libraryassembler.retrieval.models import Release
from sqlalchemy import select

ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
BOOK_FORMATS = ["epub", "azw3", "mobi", "pdf"]
AUDIO_FORMATS = ["m4b", "mp3"]


def candidate(title, *, size=2_000_000, categories=(7020,), password=0, seeders=None, guid=None, protocol="usenet"):
    return Candidate(title=title, guid=guid or title, link="https://i.example/get/" + (guid or "x"), size=size,
                     categories=tuple(categories), published=None, protocol=protocol, seeders=seeders,
                     password=password)


def verdict(name, title="The Way of Kings", authors=("Brandon Sanderson",), **extra):
    kind = extra.pop("kind", MediaKind.BOOK)
    formats = AUDIO_FORMATS if kind is MediaKind.AUDIOBOOK else BOOK_FORMATS
    found = judge.judge(candidate(name, **extra), kind=kind, title=title, authors=authors, formats=formats)
    return found.code if found else None


# --- the name -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [
    "Sanderson.Brandon.-.The.Way.of.Kings.(2010).EPUB-INVENTED",
    "Brandon Sanderson - The Way of Kings [epub]",
    "The Way of Kings by Brandon Sanderson (2010) [EPUB]",
    "brandon_sanderson-the_way_of_kings-retail-ebook",
    "Way of Kings - Sanderson, Brandon - 2010 - mobi",
])
def test_a_name_with_the_title_and_the_authors_surname_and_nothing_else_is_accepted(name):
    assert verdict(name) is None


@pytest.mark.parametrize("name, code", [
    ("Brandon Sanderson - Words of Radiance [epub]", "release_name_mismatch"),
    ("The Way of Kings [epub]", "release_name_ambiguous"),  # no author: cannot tell
    ("Brandon Sanderson - The Way of Kings Prelude [epub]", "release_name_ambiguous"),
    ("Brandon Sanderson - Before The Way of Kings [epub]", "release_name_ambiguous"),
    ("Stormlight 1 - The Way of Kings - Brandon Sanderson [epub]", "release_name_ambiguous"),
    ("Some Other Author - The Way of Kings [epub]", "release_name_ambiguous"),
    ("Brandon Sanderson [epub]", "release_name_mismatch"),
    ("Brandon Sanderson - Way Kings [epub]", "release_name_mismatch"),
])
def test_a_name_that_is_not_clearly_this_book_is_skipped_never_guessed(name, code):
    assert verdict(name) == code


@pytest.mark.parametrize("name", [
    "Frank Herbert - Dune (Books 1-6)",
    "Frank Herbert - Dune Complete Series [epub]",
    "Frank Herbert - Dune Vol 2 [epub]",
    "Frank Herbert - Dune Part 1 [epub]",
])
def test_a_bundle_or_a_part_is_not_the_book_and_is_skipped_as_ambiguous(name):
    """Found on the first real search: a six-book bundle was accepted as "Dune" ("books" and digits were noise)."""
    assert verdict(name, title="Dune", authors=("Frank Herbert",), categories=()) == "release_name_ambiguous"


def test_a_short_title_is_not_the_longer_title_that_contains_it():
    for name in ("Frank Herbert - Dune Messiah [epub]", "Frank Herbert - Children of Dune [epub]",
                 "Frank Herbert - Dune - Chronicles [epub]"):
        assert verdict(name, title="Dune", authors=("Frank Herbert",)) == "release_name_ambiguous", name
    assert verdict("Frank Herbert - Dune (1965) [epub]", title="Dune", authors=("Frank Herbert",)) is None


def test_a_media_with_no_author_cannot_be_matched_with_confidence():
    assert verdict("Brandon Sanderson - The Way of Kings [epub]", authors=()) == "release_name_ambiguous"


def test_accents_case_and_a_leading_the_do_not_matter_but_every_title_word_must_be_there():
    assert verdict("jose saramago - ensaio sobre a cegueira [epub]", title="Ensaio sobre a Cegueira",
                   authors=("José Saramago",)) is None
    assert verdict("saramago - ensaio cegueira [epub]", title="Ensaio sobre a Cegueira",
                   authors=("José Saramago",)) == "release_name_mismatch"


# --- the other rules ------------------------------------------------------------------------------------------------


def test_the_other_rules_each_give_their_own_reason():
    name = "Brandon Sanderson - The Way of Kings [epub]"
    assert verdict(name, categories=(3030,)) == "release_wrong_kind"
    assert verdict("Brandon Sanderson - The Way of Kings [m4b]", categories=()) == "release_wrong_kind"
    assert verdict(name, password=2) == "release_password_protected"
    assert verdict(name + " passworded protected password") == "release_password_protected"
    assert verdict(name, size=500) == "release_size_implausible"
    assert verdict(name, size=900 * 1024 ** 2) == "release_size_implausible"
    assert verdict("Brandon Sanderson - The Way of Kings [djvu]") == "release_format_not_listed"
    assert verdict(name, size=None) is None  # an indexer that does not say how big is not a rejection
    assert verdict(name, categories=(7000, 7020)) is None


def test_an_audiobook_is_judged_by_its_own_size_range_and_formats():
    name = "Brandon Sanderson - The Way of Kings [m4b] unabridged"
    assert verdict(name, kind=MediaKind.AUDIOBOOK, categories=(3030,), size=1_500_000_000) is None
    assert verdict(name, kind=MediaKind.AUDIOBOOK, categories=(3030,), size=2_000_000) == "release_size_implausible"
    assert verdict("Brandon Sanderson - The Way of Kings [flac]", kind=MediaKind.AUDIOBOOK, categories=(3030,),
                   size=1_500_000_000) == "release_format_not_listed"
    assert verdict("Brandon Sanderson - The Way of Kings [epub]", kind=MediaKind.AUDIOBOOK,
                   categories=(7020,)) == "release_wrong_kind"


def test_every_rejection_reads_as_a_sentence_with_its_details():
    found = judge.judge(candidate("Brandon Sanderson - The Way of Kings [djvu]"), kind=MediaKind.BOOK,
                        title="The Way of Kings", authors=["Brandon Sanderson"], formats=BOOK_FORMATS)

    assert found.sentence == "The release is djvu, which is not on the ebook format list (epub, azw3, mobi, pdf)."


# --- edition constraints --------------------------------------------------------------------------------------------


def constrained(name, **constraints):
    return judge.judge(candidate(name), kind=MediaKind.BOOK, title="The Way of Kings", authors=["Brandon Sanderson"],
                       formats=BOOK_FORMATS, constraints=judge.Constraints(**constraints))


def test_a_name_that_states_a_strong_field_in_conflict_is_rejected_and_one_that_agrees_meets_it():
    base = "Brandon Sanderson - The Way of Kings [epub]"

    assert constrained(base + " ISBN 9780765326355", isbn="9780765326355") is None
    conflict = constrained(base + " ISBN 978-0-7653-2635-5", isbn="9780765365293")
    assert conflict.code == "release_edition_not_met" and conflict.details["field"] == "ISBN"
    assert constrained(base + " B003P2WO5E", asin="B003P2WO5E") is None
    assert constrained(base + " B00AAAAAAA", asin="B003P2WO5E").details["field"] == "ASIN"
    assert constrained(base + " narrated by Michael Kramer unabridged", narrator="Michael Kramer") is None
    assert constrained(base + " narrated by Someone Else unabridged", narrator="Michael Kramer").details[
        "field"] == "narrator"
    assert constrained(base, isbn="9780765326355", narrator="Michael Kramer", year=2010, publisher="Tor") is None
    assert constrained(base + " (2011)", year=2010) is None  # a weak field never rejects


def test_a_release_that_meets_a_constraint_beats_one_that_says_nothing_even_in_a_worse_format(session_with_indexers):
    session, usenet, torrents = session_with_indexers
    wanted = judge.Constraints(isbn="9780765326355")
    silent = candidate("Brandon Sanderson - The Way of Kings [epub]", guid="a")
    meets = candidate("Brandon Sanderson - The Way of Kings [pdf] 9780765326355", guid="b")

    ranked = judge.evaluate(session, [(usenet, [silent, meets])], kind=MediaKind.BOOK, title="The Way of Kings",
                            authors=["Brandon Sanderson"], formats=BOOK_FORMATS, constraints=wanted)

    assert [item.candidate.guid for item in ranked] == ["b", "a"] and ranked[0].meets_constraints


# --- choosing ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def session(ready_app):
    session = get_session_factory(ready_app)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture(autouse=True)
def no_testers(monkeypatch):
    monkeypatch.setattr(connections, "TESTERS", {})


@pytest.fixture
def session_with_indexers(session):
    usenet = connections.add_indexer(session, ADMIN, name="Usenet", protocol="usenet", url="https://u.example/api",
                                     priority=20)
    torrents = connections.add_indexer(session, ADMIN, name="Torrents", protocol="torrent", url="https://t.example/api",
                                       priority=10)
    return session, usenet, torrents


def pick(session, found, formats=BOOK_FORMATS):
    ranked = judge.evaluate(session, found, kind=MediaKind.BOOK, title="The Way of Kings",
                            authors=["Brandon Sanderson"], formats=formats)
    return ranked


def test_the_choice_is_the_highest_format_then_the_indexers_priority_then_seeders(session_with_indexers):
    session, usenet, torrents = session_with_indexers
    name = "Brandon Sanderson - The Way of Kings [{}]"
    found = [(usenet, [candidate(name.format("pdf"), guid="u-pdf"), candidate(name.format("epub"), guid="u-epub"),
                       candidate("Brandon Sanderson - The Way of Kings", guid="u-none")]),
             (torrents, [candidate(name.format("epub"), guid="t-epub-3", seeders=3, protocol="torrent"),
                         candidate(name.format("epub"), guid="t-epub-9", seeders=9, protocol="torrent"),
                         candidate(name.format("azw3"), guid="t-azw3", seeders=50, protocol="torrent")])]

    ranked = pick(session, found)

    assert [item.candidate.guid for item in ranked] == ["t-epub-9", "t-epub-3", "u-epub", "t-azw3", "u-pdf", "u-none"]
    assert judge.choose(ranked).candidate.guid == "t-epub-9"
    # Same format and priority: more seeders wins.
    same = [(torrents, [candidate(name.format("epub"), guid="few", seeders=1, protocol="torrent"),
                        candidate(name.format("epub"), guid="many", seeders=40, protocol="torrent")])]
    assert judge.choose(pick(session, same)).candidate.guid == "many"


def test_a_format_not_on_the_list_ranks_below_every_listed_one_and_a_name_with_none_just_above():
    assert judge.format_rank("epub", BOOK_FORMATS) < judge.format_rank("pdf", BOOK_FORMATS)
    assert judge.format_rank("pdf", BOOK_FORMATS) < judge.format_rank(None, BOOK_FORMATS)
    assert judge.format_rank(None, BOOK_FORMATS) < judge.format_rank("lit", BOOK_FORMATS)


def test_interactive_search_lists_everything_accepted_first_with_the_reason_for_each_rejection(session_with_indexers):
    session, usenet, _ = session_with_indexers
    found = [(usenet, [candidate("Brandon Sanderson - Words of Radiance [epub]", guid="no"),
                       candidate("Brandon Sanderson - The Way of Kings [epub]", guid="yes"),
                       candidate("Brandon Sanderson - The Way of Kings [epub]", guid="zip", password=2)])]

    ranked = pick(session, found)

    assert [(item.candidate.guid, item.rejection.code if item.rejection else None) for item in ranked] == [
        ("yes", None), ("no", "release_name_mismatch"), ("zip", "release_password_protected")]
    assert judge.choose(pick(session, [(usenet, [])])) is None


# --- the blocklist ------------------------------------------------------------------------------------------------


def seen(session, indexer, name="Brandon Sanderson - The Way of Kings [epub]", guid="g1", size=2_000_000):
    return judge.remember(session, indexer, candidate(name, guid=guid, size=size), now=NOW)


def test_a_release_is_remembered_once_and_its_volatile_facts_kept_current(session_with_indexers):
    session, usenet, torrents = session_with_indexers
    first = judge.remember(session, torrents, candidate("A", guid="x", seeders=1, protocol="torrent"), now=NOW)

    again = judge.remember(session, torrents, candidate("A", guid="x", seeders=7, protocol="torrent"),
                           now=NOW + timedelta(hours=1))

    assert again is first and (again.seeders, again.first_seen_at, again.last_seen_at) == (
        7, NOW, NOW + timedelta(hours=1))
    assert len(session.scalars(select(Release)).all()) == 1
    other = judge.remember(session, usenet, candidate("A", guid="x"), now=NOW)  # the same id at another indexer
    assert other.id != first.id


def test_a_blocked_release_is_rejected_with_who_and_when_and_it_matches_across_indexers(session_with_indexers):
    session, usenet, torrents = session_with_indexers
    release = seen(session, usenet)

    entry = judge.block(session, ADMIN, release, code="manual_blocked_by_member", note="  wrong edition  ", now=NOW)

    assert (entry.blocked_by, entry.reason_code) == ("Ana", "manual_blocked_by_member")
    assert entry.reason_details["note"] == "wrong edition"
    same_place = judge.judge(candidate(release.title, guid="g1", size=2_000_000), kind=MediaKind.BOOK,
                             title="The Way of Kings", authors=["Brandon Sanderson"], formats=BOOK_FORMATS,
                             block=judge.blocked(session, usenet.id, candidate(release.title, guid="g1")))
    assert same_place.code == "release_on_blocklist" and "by Ana" in same_place.sentence
    # The same name and size at another indexer, under another id, is the same release.
    elsewhere = candidate(release.title, guid="other-id", size=2_000_000)
    assert judge.blocked(session, torrents.id, elsewhere) is entry
    # A different size at another indexer is not.
    assert judge.blocked(session, torrents.id, candidate(release.title, guid="o2", size=3_000_000)) is None
    ranked = judge.evaluate(session, [(torrents, [elsewhere])], kind=MediaKind.BOOK, title="The Way of Kings",
                            authors=["Brandon Sanderson"], formats=BOOK_FORMATS)
    assert ranked[0].rejection.code == "release_on_blocklist"


def test_blocking_twice_changes_nothing_and_a_block_removed_by_hand_is_kept_as_a_record(session_with_indexers):
    session, usenet, _ = session_with_indexers
    release = seen(session, usenet)
    entry = judge.block(session, ADMIN, release, code="manual_blocked_by_member", now=NOW)

    assert judge.block(session, ADMIN, release, code="manual_blocked_by_member", now=NOW) is entry
    assert judge.blocklist(session) == [entry]

    judge.unblock(session, ADMIN, entry.id, now=NOW + timedelta(days=1))

    assert judge.blocklist(session) == [] and judge.blocklist(session, live_only=False) == [entry]
    assert (entry.removed_by, entry.removed_at) == ("Ana", NOW + timedelta(days=1))
    assert judge.blocked(session, usenet.id, candidate(release.title, guid="g1")) is None  # a manual pick overrides
    with pytest.raises(Refusal) as again:
        judge.unblock(session, ADMIN, entry.id)
    assert again.value.code == "blocklist_entry_removed"
    with pytest.raises(Refusal) as missing:
        judge.unblock(session, ADMIN, 999)
    assert missing.value.code == "blocklist_entry_not_found"
    entities = session.scalars(select(Entity).where(Entity.kind == "release")).all()
    assert [item.attributes["blocked"] for item in entities] == [True, False]


def test_an_automatic_block_names_the_failure_that_caused_it(session_with_indexers):
    session, _, torrents = session_with_indexers
    release = judge.remember(session, torrents, candidate("A torrent", guid="t", protocol="torrent"), now=NOW)

    entry = judge.block(session, Acting(Actor.library("grabber"), Role.ADMIN, Through.BACKGROUND, None), release,
                        code="grab_stalled", details={"timeout": 86400}, now=NOW)

    assert (entry.blocked_by, entry.reason_code) == ("grabber", "grab_stalled")
    assert entry.reason_details == {"timeout": 86400}


def test_an_indexer_that_has_releases_or_blocks_is_not_deleted(session_with_indexers):
    session, usenet, torrents = session_with_indexers
    judge.remember(session, usenet, candidate("A", guid="x"), now=NOW)

    with pytest.raises(Refusal) as caught:
        connections.remove_indexer(session, ADMIN, usenet.id)

    assert caught.value.code == "connection_has_history"
    connections.remove_indexer(session, ADMIN, torrents.id)  # one with none can go


# --- a title with a subtitle (#233) -----------------------------------------------------------------------------------


SUBTITLED = "Leviathan Wakes: A Novel"
COREY = ("James S. A. Corey",)


@pytest.mark.parametrize("name", [
    "James S. A. Corey - Leviathan Wakes [epub]",
    "James S. A. Corey - Leviathan Wakes - A Novel [epub]",
    "Leviathan Wakes (2011) by James S. A. Corey [mobi]",
])
def test_a_release_without_the_subtitle_matches_a_title_that_has_one(name):
    assert verdict(name, title=SUBTITLED, authors=COREY) is None


@pytest.mark.parametrize("name, code", [
    ("James S. A. Corey - Leviathan Wakes Sequel [epub]", "release_name_ambiguous"),
    ("James S. A. Corey - Before Leviathan Wakes [epub]", "release_name_ambiguous"),
    ("Leviathan Wakes [epub]", "release_name_ambiguous"),  # still no author to check the name against
    ("James S. A. Corey - Caliban's War [epub]", "release_name_mismatch"),
])
def test_the_main_title_is_judged_by_the_same_strict_rule(name, code):
    assert verdict(name, title=SUBTITLED, authors=COREY) == code


def test_the_main_title_is_what_is_asked_of_the_indexers_and_a_title_with_no_subtitle_is_unchanged():
    from libraryassembler.library.names import main_title

    assert main_title(SUBTITLED) == "Leviathan Wakes" and main_title("Dune") == "Dune"
    assert main_title("Spider-Man: Homecoming") == "Spider-Man" and main_title("Spider-Man") == "Spider-Man"
    assert main_title("A - B") == "A" and main_title(": odd") == ": odd"


# --- series tags, bare numbers and ambiguity reasons -----------------------------------------------------------------


EXPANSE_2 = (judge.SeriesPlace("The Expanse", 2),)


@pytest.mark.parametrize("name", [
    "Caliban's War by James S. A. Corey (The Expanse Book 2)",
    "Caliban's War by James S. A. Corey (The Expanse, Book 2) [epub]",
    "Caliban's War - James S. A. Corey (The Expanse #2) [epub]",
    "Caliban's War - James S. A. Corey (The Expanse, Book 2 of 9) [epub]",
    "Caliban's War - James S. A. Corey (Book 2 of The Expanse) [epub]",
    "Caliban's War - James S. A. Corey (The Expanse Series, Book 2) [epub]",
    "Caliban's War - James S. A. Corey (The Expanse) [epub]",
    "The Expanse 02 - Caliban's War - James S. A. Corey [epub]",
    "The Expanse Book 2 - Caliban's War - James S. A. Corey [epub]",
    "James S. A. Corey - The Expanse #2 - Caliban's War [epub]",
    "The Expanse 02 - 2012 - Caliban's War - James S. A. Corey [epub]",
])
def test_a_known_series_and_matching_position_are_accepted(name):
    found = judge.judge(candidate(name), kind=MediaKind.BOOK, title="Caliban's war", authors=COREY,
                        formats=BOOK_FORMATS, memberships=EXPANSE_2)
    assert found is None


def test_a_known_series_with_a_decimal_position_or_same_name_as_title_matches_only_its_own_place():
    assert judge.match_name("Strange Dogs by James S. A. Corey (The Expanse Book 6.5)",
                            "Strange Dogs", COREY,
                            memberships=(judge.SeriesPlace("The Expanse", 6.5),)).verdict == "confident"
    dune = (judge.SeriesPlace("Dune", 1),)
    assert judge.match_name("Frank Herbert - Dune (Dune Book 1) [epub]", "Dune", ("Frank Herbert",),
                            memberships=dune).verdict == "confident"
    wrong = judge.match_name("Frank Herbert - Dune (Dune Book 2) [epub]", "Dune", ("Frank Herbert",),
                             memberships=dune)
    assert wrong.verdict == "ambiguous" and "book 2 of “Dune”, not book 1" in wrong.why


@pytest.mark.parametrize("name", [
    "Caliban's War by James S. A. Corey (The Expanse Book 3)",
    "Caliban's War by James S. A. Corey (The Expanse, Book 3 of 9)",
    "Caliban's War by James S. A. Corey (Book 3 of The Expanse)",
    "The Expanse 03 - Caliban's War - James S. A. Corey [epub]",
    "Caliban's War by James S. A. Corey (Expanse Book 3)",
])
def test_a_conflicting_series_position_is_rejected_with_an_explanation(name):
    found = judge.judge(candidate(name), kind=MediaKind.BOOK, title="Caliban's war", authors=COREY,
                        formats=BOOK_FORMATS, memberships=EXPANSE_2)
    assert found is not None and found.code == "release_name_ambiguous"
    assert "book 3 of “The Expanse”, not book 2" in found.sentence


def test_an_abbreviated_series_tag_still_checks_an_overlapping_known_position():
    stormlight = (judge.SeriesPlace("The Stormlight Archive", 1),)
    assert judge.match_name("Brandon Sanderson - The Way of Kings (Stormlight Book 1) [epub]",
                            "The Way of Kings", ("Brandon Sanderson",), memberships=stormlight).verdict == "confident"
    wrong = judge.match_name("Brandon Sanderson - The Way of Kings (Stormlight Book 2) [epub]",
                             "The Way of Kings", ("Brandon Sanderson",), memberships=stormlight)
    assert wrong.verdict == "ambiguous" and "book 2 of “The Stormlight Archive”, not book 1" in wrong.why


@pytest.mark.parametrize("name", [
    "Caliban's War by James S. A. Corey (The Expanse Book 2)",
    "Caliban's War by James S. A. Corey (The Expanse, Book 2) [epub]",
    "Caliban's War by James S. A. Corey (The Expanse #2)",
    "Caliban's War by James S. A. Corey [The Expanse 02] [epub]",
    "Caliban's War by James S. A. Corey (The Expanse, Vol. 2)",
    "Caliban's War by James S. A. Corey (Book 2 of The Expanse)",
    "Caliban's War by James S. A. Corey (The Expanse, Book 2 of 9)",
    "Caliban's War by James S. A. Corey (The Expanse Book 2, 2012) [epub]",
    "Caliban's War by James S. A. Corey (The Expanse Series, Book 2)",
])
def test_a_trailing_parenthetical_series_tag_with_a_number_is_accepted_even_when_no_series_is_linked(name):
    assert verdict(name, title="Caliban's war", authors=COREY) is None


@pytest.mark.parametrize("name", [
    "Frank Herbert - Dune (Book 2) [epub]",
    "Frank Herbert - Dune (Vol 2) [epub]",
    "Frank Herbert - Dune (Part 1) [epub]",
    "Frank Herbert - Dune (Dune Part 1) [epub]",
    "Frank Herbert - Dune (Dune Book 2) [epub]",
    "Frank Herbert - Dune (Dune Books 1-6) [epub]",
    "Frank Herbert - Dune (Dune Omnibus 1) [epub]",
    "Frank Herbert - Dune (Dune Companion 1) [epub]",
    "Frank Herbert - Dune (Unabridged 2) [epub]",
    "Caliban's War by James S. A. Corey (The Expanse Books 1-3)",
    "Caliban's War by James S. A. Corey (The Expanse Complete Series)",
])
def test_a_range_part_or_non_series_parenthetical_is_still_rejected(name):
    title = "Caliban's war" if "Caliban" in name else "Dune"
    authors = COREY if "Caliban" in name else ("Frank Herbert",)
    assert verdict(name, title=title, authors=authors) == "release_name_ambiguous"


def test_a_bare_number_beside_a_title_is_rejected_while_years_bitrates_isbns_and_title_numbers_pass():
    assert verdict("Frank Herbert - Dune 2 [epub]", title="Dune", authors=("Frank Herbert",)) == (
        "release_name_ambiguous")
    assert verdict("Frank Herbert - Dune 03 [epub]", title="Dune", authors=("Frank Herbert",)) == (
        "release_name_ambiguous")
    assert verdict("Frank Herbert - Dune (1965) [epub]", title="Dune", authors=("Frank Herbert",)) is None
    assert verdict("Frank Herbert - Dune 128 kbps [m4b]", title="Dune", authors=("Frank Herbert",),
                   kind=MediaKind.AUDIOBOOK, categories=(3030,), size=500_000_000) is None
    assert verdict("Joseph Heller - Catch-22 [epub]", title="Catch-22", authors=("Joseph Heller",)) is None
    assert verdict("George Orwell - 1984 (1949) [epub]", title="1984", authors=("George Orwell",)) is None


def test_ambiguous_rejections_say_what_was_unclear():
    no_author_media = judge.judge(candidate("Brandon Sanderson - The Way of Kings [epub]"), kind=MediaKind.BOOK,
                                  title="The Way of Kings", authors=(), formats=BOOK_FORMATS)
    assert "this media has no author to check against" in no_author_media.sentence

    no_author_name = judge.judge(candidate("The Way of Kings [epub]"), kind=MediaKind.BOOK,
                                 title="The Way of Kings", authors=("Brandon Sanderson",), formats=BOOK_FORMATS)
    assert "no author is named in it" in no_author_name.sentence

    extra_word = judge.judge(candidate("Brandon Sanderson - The Way of Kings Prelude [epub]"), kind=MediaKind.BOOK,
                             title="The Way of Kings", authors=("Brandon Sanderson",), formats=BOOK_FORMATS)
    assert "extra word beside the title: “prelude”" in extra_word.sentence

    bare_number = judge.judge(candidate("Frank Herbert - Dune 2 [epub]"), kind=MediaKind.BOOK,
                              title="Dune", authors=("Frank Herbert",), formats=BOOK_FORMATS)
    assert "extra word beside the title: “2”" in bare_number.sentence

    book_range = judge.judge(candidate("Frank Herbert - Dune (Books 1-6)"), kind=MediaKind.BOOK,
                             title="Dune", authors=("Frank Herbert",), formats=BOOK_FORMATS)
    assert "it names a range of books, not a single book" in book_range.sentence


@pytest.mark.parametrize("name", [
    "Frank Herbert - Dune (Dune Messiah Book 2) [epub]",
    "Frank Herbert - Dune (Dune Messiah Book 1) [epub]",
    "Frank Herbert - Dune (Children of Dune Book 3) [epub]",
    "Frank Herbert - Dune (Dune Chronicles Book 2) [epub]",
])
def test_a_parenthetical_embedding_the_title_as_another_book_is_rejected_linked_or_unlinked(name):
    assert verdict(name, title="Dune", authors=("Frank Herbert",)) == "release_name_ambiguous"
    linked = judge.judge(candidate(name), kind=MediaKind.BOOK, title="Dune", authors=("Frank Herbert",),
                         formats=BOOK_FORMATS, memberships=(judge.SeriesPlace("Dune", 1),))
    assert linked is not None and linked.code == "release_name_ambiguous"


def test_a_linked_media_rejects_an_unrelated_parenthetical_series_tag_but_accepts_a_standalone_series_segment():
    unrelated = judge.judge(candidate("Caliban's War by James S. A. Corey (Some Spin-off Book 2) [epub]"),
                            kind=MediaKind.BOOK, title="Caliban's war", authors=COREY, formats=BOOK_FORMATS,
                            memberships=EXPANSE_2)
    assert unrelated is not None and unrelated.code == "release_name_ambiguous"
    segment = judge.judge(candidate("The Expanse - Caliban's War - James S. A. Corey [epub]"),
                          kind=MediaKind.BOOK, title="Caliban's war", authors=COREY, formats=BOOK_FORMATS,
                          memberships=EXPANSE_2)
    assert segment is None


def test_sibling_books_by_the_same_author_reject_ambiguous_parentheticals_without_blocking_the_book_itself():
    herbert = ("Frank Herbert",)
    rejected = judge.judge(candidate("Frank Herbert - Dune (God Emperor Book 4) [epub]"), kind=MediaKind.BOOK,
                           title="Dune", authors=herbert, formats=BOOK_FORMATS,
                           other_titles=("Dune Messiah", "God Emperor"))
    assert rejected is not None and rejected.code == "release_name_ambiguous"
    assert "another book by this author: “God Emperor”" in rejected.sentence

    messiah = judge.judge(candidate("Frank Herbert - Dune (Dune Messiah Book 2) [epub]"), kind=MediaKind.BOOK,
                          title="Dune", authors=herbert, formats=BOOK_FORMATS,
                          other_titles=("Dune Messiah",))
    assert messiah is not None and "another book by this author: “Dune Messiah”" in messiah.sentence

    # A shorter sibling title contained in the wanted title does not reject the longer book.
    assert judge.judge(candidate("Frank Herbert - Dune Messiah (Dune Book 2) [epub]"), kind=MediaKind.BOOK,
                       title="Dune Messiah", authors=herbert, formats=BOOK_FORMATS,
                       memberships=(judge.SeriesPlace("Dune", 2),), other_titles=("Dune",)) is None
    # A sibling title that is purely a noise word does not block other releases.
    assert judge.judge(candidate("Frank Herbert - Dune retail [epub]"), kind=MediaKind.BOOK,
                       title="Dune", authors=herbert, formats=BOOK_FORMATS, other_titles=("Retail",)) is None
