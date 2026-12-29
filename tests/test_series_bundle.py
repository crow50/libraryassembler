"""A series bundle counts as a match when the whole series is wanted, and is split on import (#226, slice 10).

A bundle never matches a want for one book (#223's rule stays), a bundle of another series or a release that is only
one book never matches the series, and on import each file goes to the book the library knows; a file that is none of
them waits for a look instead of being made into a new book.
"""
from __future__ import annotations

import pytest
from libraryassembler.ingestion.models import Arrival, ItemState
from libraryassembler.library import media as media_service
from libraryassembler.library import series as series_service
from libraryassembler.library.models import SeriesWant
from libraryassembler.retrieval import grabs, judge, wanted
from libraryassembler.retrieval.models import Grab
from sqlalchemy import select

from test_grabs import NOW, Indexer, isolated, item, rss, tick, world  # noqa: F401  (fixtures: the world, no waits)
from test_identification import epub
from test_placement import ADMIN, KINGS, SANDERSON
from test_recycle import library  # noqa: F401  (fixture)

SERIES = "The Stormlight Archive"
AUTHORS = (SANDERSON,)
BUNDLE = "Brandon Sanderson - The Stormlight Archive Complete Series [epub]"


@pytest.mark.parametrize("name", [
    BUNDLE,
    "Sanderson, Brandon - Stormlight Archive (Books 1-4) [epub]",
    "Brandon.Sanderson.The.Stormlight.Archive.Series.EPUB-INVENTED",
    "Brandon Sanderson's The Stormlight Archive series EPUB",
    "Brandon Sanderson - The Stormlight Archive Book Pack [epub]",
    "Brandon Sanderson - The Stormlight Archive 4 Book Pack [epub]",
    "Brandon Sanderson - The Stormlight Archive Complete Bundle [epub]",
    "Brandon Sanderson - The Stormlight Archive Book 1-4 [epub]",
    "Brandon Sanderson - The Stormlight Archive Books 1 to 4 [epub]",
    "Brandon Sanderson - The Stormlight Archive (1-4) [epub]",
    "Brandon Sanderson - The Stormlight Archive #1-4 [epub]",
    "Brandon Sanderson - The Stormlight Archive Books 1-4 + Novellas [epub]",
    "The Stormlight Archive Book Pack by Brandon Sanderson",
])
def test_a_name_that_carries_the_series_the_author_and_says_it_is_several_books_is_a_bundle_of_it(name):
    assert judge.match_series_bundle(name, [SERIES], AUTHORS) == SERIES


@pytest.mark.parametrize("name", [
    "Brandon Sanderson - The Stormlight Archive 1 - The Way of Kings [epub]",  # one book of it
    "Brandon Sanderson - The Stormlight Archive Book 1 [epub]",  # one book, not a pack
    "Brandon Sanderson - The Stormlight Archive (2010-2024) [epub]",  # years, not a book range
    "Brandon Sanderson - Mistborn Complete Series [epub]",  # another series
    "Brandon Sanderson - The Stormlight Archive and Mistborn Complete Series [epub]",  # two series
    "The Stormlight Archive Complete Series [epub]",  # no author to check against
    "Some Other Author - The Stormlight Archive Complete Series [epub]",
    "Brandon Sanderson - The Stormlight Archive [epub]",  # says nothing about being several books
])
def test_a_bundle_of_something_else_or_a_single_book_is_not_a_bundle_of_the_series(name):
    assert judge.match_series_bundle(name, [SERIES], AUTHORS) is None


def test_a_bundle_is_accepted_only_when_a_series_is_given_and_a_single_book_want_still_skips_it(world):  # noqa: F811
    from libraryassembler.library.kinds import MediaKind
    from test_judge import candidate

    cand = candidate(BUNDLE, size=400 * 1024 ** 2)  # more than one ebook's size cap, within a bundle's
    ask = dict(kind=MediaKind.BOOK, title=KINGS, authors=AUTHORS, formats=["epub"])

    plain = judge.evaluate(world.session, [(world.usenet, [cand])], **ask)
    with_series = judge.evaluate(world.session, [(world.usenet, [cand])], **ask, series=[SERIES])

    assert not plain[0].accepted and plain[0].rejection.code == "release_size_implausible"
    assert with_series[0].accepted and with_series[0].bundle_of == SERIES


def wanted_series(world):  # noqa: F811
    """The book wanted, a second book in the same series, and the whole series wanted as ebooks."""
    session = world.session
    second = media_service.create_media(session, ADMIN, kind="book", title="Words of Radiance", authors=AUTHORS,
                                        wanted=True)
    for one, place in ((world.media, 1), (second, 2)):
        series_service.link(session, ADMIN, one.id, SERIES, openlibrary_key="OL1L", position=place)
    found = series_service.ensure(session, SERIES, "OL1L")
    session.add(SeriesWant(series_id=found.id, kind="book", created_by_id=1, created_by="Ana", created_at=NOW))
    session.commit()
    return second


def test_a_bundle_is_grabbed_once_for_a_wanted_series_and_split_on_import(world):  # noqa: F811
    second = wanted_series(world)
    world.feed = Indexer(**{"usenet.example": rss(item(BUNDLE, "b1", size=60_000_000))})

    done = tick(world)
    attempt = world.session.scalars(select(Grab)).one()
    folder = world.complete / "Stormlight"
    folder.mkdir()
    (folder / "The Way of Kings.epub").write_bytes(epub(KINGS, (SANDERSON,)))
    (folder / "Words of Radiance.epub").write_bytes(epub("Words of Radiance", (SANDERSON,)))
    (folder / "Oathbringer.epub").write_bytes(epub("Oathbringer", (SANDERSON,)))
    world.usenet_fake.finish(attempt.handle, "/downloads/complete/Stormlight")
    tick(world, 1)
    from libraryassembler.ingestion import recovery

    recovery.organize_waiting(world.session, grabs.GRABBER)
    tick(world, 2)
    world.session.commit()

    assert done["grabbed"] == 1 and attempt.bundle_of == SERIES
    arrival = world.session.scalars(select(Arrival)).one()
    states = {entry.label: entry.state for entry in arrival.items}
    assert sorted(states.values()).count(ItemState.ORGANIZED.value) == 2
    waiting = [entry for entry in arrival.items if entry.state == ItemState.IN_REVIEW.value]
    assert len(waiting) == 1 and waiting[0].reason_code == "review_bundle_unknown_book"
    assert world.session.scalar(select(media_service.Media).where(media_service.Media.title == "Oathbringer")) is None
    world.session.refresh(world.media)
    world.session.refresh(second)
    assert world.media.copies and second.copies and not world.media.wanted and not second.wanted


def test_the_release_page_says_why_a_bundle_was_accepted(world):  # noqa: F811
    from libraryassembler.library.kinds import MediaKind
    from test_judge import candidate

    wanted_series(world)
    judged = judge.evaluate(world.session, [(world.usenet, [candidate(BUNDLE, size=60_000_000)])],
                            kind=MediaKind.BOOK, title=KINGS, authors=AUTHORS, formats=["epub"],
                            series=series_service.whole_series_wanted(world.session, world.media))

    row = wanted.Row(judged[0], None)

    assert row.verdict == "accepted: this is the whole series “The Stormlight Archive” you want"


def test_with_no_series_wanted_the_same_bundle_is_still_skipped_as_it_was(world):  # noqa: F811
    world.feed = Indexer(**{"usenet.example": rss(item(BUNDLE, "b1", size=60_000_000))})

    done = tick(world)

    assert done["grabbed"] == 0 and world.session.scalars(select(Grab)).all() == []


def test_interactive_search_and_pick_use_the_medias_series_membership_and_accept_book_packs(world):  # noqa: F811
    wanted_series(world)
    prefixed = f"{SERIES} 01 - {KINGS} - {SANDERSON} [epub]"
    wrong_num = f"{KINGS} by {SANDERSON} ({SERIES} Book 3) [epub]"
    pack = f"{SANDERSON} - {SERIES} Book Pack [epub]"
    feed = Indexer(**{"usenet.example": rss(item(prefixed, "p1"), item(wrong_num, "w1"),
                                            item(pack, "pk1", size=60_000_000))})

    found = wanted.interactive(world.session, ADMIN, world.media.id, now=NOW, transport=feed)
    by_title = {row.release.title: row for row in found.rows}

    assert by_title[pack].judged.accepted and by_title[pack].judged.bundle_of == SERIES
    assert by_title[prefixed].judged.accepted and by_title[prefixed].judged.bundle_of is None
    assert not by_title[wrong_num].judged.accepted
    assert "book 3 of “The Stormlight Archive”, not book 1" in by_title[wrong_num].verdict

    picked = wanted.pick(world.session, ADMIN, world.media.id, by_title[prefixed].release.id, now=NOW)
    assert picked.forced is False


def test_interactive_search_uses_sibling_books_in_the_library_to_reject_unrelated_titles(world):  # noqa: F811
    dune = media_service.create_media(world.session, ADMIN, kind="book", title="Dune",
                                      authors=("Frank Herbert",), wanted=True)
    media_service.create_media(world.session, ADMIN, kind="book", title="God Emperor",
                               authors=("Frank Herbert",), wanted=False)
    mistborn = media_service.create_media(world.session, ADMIN, kind="book", title="Mistborn",
                                          authors=AUTHORS, wanted=False)
    well = media_service.create_media(world.session, ADMIN, kind="book", title="The Well of Ascension",
                                      authors=AUTHORS, wanted=True)
    series_service.link(world.session, ADMIN, mistborn.id, "Mistborn", openlibrary_key="OL2L", position=1)
    world.session.commit()

    wrong = "Frank Herbert - Dune (God Emperor Book 4) [epub]"
    right = "Frank Herbert - Dune [epub]"
    found = wanted.interactive(world.session, ADMIN, dune.id, now=NOW,
                               transport=Indexer(**{"usenet.example": rss(item(wrong, "w1"), item(right, "r1"))}))
    by_title = {row.release.title: row for row in found.rows}
    assert by_title[right].judged.accepted
    assert not by_title[wrong].judged.accepted
    assert "another book by this author: “God Emperor”" in by_title[wrong].verdict

    # A sibling book whose title is also its own series name (Mistborn) does not block Book 2's series tag.
    well_release = f"The Well of Ascension by {SANDERSON} (Mistborn Book 2) [epub]"
    well_found = wanted.interactive(world.session, ADMIN, well.id, now=NOW,
                                    transport=Indexer(**{"usenet.example": rss(item(well_release, "m2"))}))
    assert well_found.rows[0].judged.accepted
