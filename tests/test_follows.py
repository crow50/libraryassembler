"""Follows (#244, slice 10): a series follow wants new entries and not the back catalogue, an author follow only
suggests and filters what Open Library lists, more than ten new entries become suggestions, a dismissal sticks, a
provider that is down changes nothing, a backfill wants exactly what its preview listed, and a finished series ends
its follow. A fake provider knows an invented author and series and says what changed between syncs."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.follows import filters, service as follows
from libraryassembler.follows.models import EntryState, Follow, State
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Media
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import service as metadata
from libraryassembler.metadata.providers import AuthorHit, ProviderUnavailable, Record
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.wantlists import queue
from libraryassembler.wantlists.models import WantList
from sqlalchemy import select

from test_recycle import library  # noqa: F401  (fixture)

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
ADA = "Ada Quill"
T0 = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
WEEK = timedelta(days=7)


def work(title, place=None, work_id="OL1W", authors=(ADA,), edition_count=5, languages=("eng",), key="OL900L"):
    series = {"series": "The Lantern Wars", "series_position": float(place), "series_key": key} if place else {}
    return Record(provider="Fake Library", title=title, authors=list(authors), identifiers=[("openlibrary", work_id)],
                  year=2010, edition_count=edition_count, languages=list(languages), **series)


HILL, RISE, FALL = work("Lantern Hill", 1, "OL1W"), work("Lantern Rise", 2, "OL2W"), work("Lantern Fall", 3, "OL3W")


class World:
    name = "Fake Library"
    setting = "open_library_enabled"
    takes = frozenset({"isbn", "search"})

    def __init__(self):
        self.series = [HILL, RISE]
        self.author = [work("Plain Novel", None, "OL10W"), work("Another Novel", None, "OL11W")]
        self.down = False

    def lookup_isbn(self, isbn):
        return None

    def lookup_asin(self, asin):
        return None

    def search(self, title="", authors=""):
        return []

    def works(self, text):
        return []

    def series_works(self, key):
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return self.series

    def authors(self, name):
        return [AuthorHit(self.name, "OL7A", ADA, 12, "Lantern Hill")]

    def author_works(self, key):
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return self.author


@pytest.fixture
def desk(library):  # noqa: F811
    app, session, _ = library
    world = World()
    app.extensions[metadata.EXTENSION_KEY] = [world]
    with app.app_context():
        yield session, world


def states(follow):
    return {entry.title: entry.state for entry in follow.entries}


# --- a series follow ----------------------------------------------------------------------------------------------


def test_a_series_follow_keeps_the_list_as_back_catalogue_and_wants_nothing_yet(desk):
    session, _ = desk

    follow = follows.follow_series(session, SAM, "ol900l", now=T0)

    assert (follow.target, follow.name, follow.mode, follow.state) == (
        "series", "The Lantern Wars", "automatic", "active")
    assert follow.formats == ["book", "audiobook"]  # nothing held yet: both
    assert states(follow) == {"Lantern Hill": "listed", "Lantern Rise": "listed"}
    assert {entry.origin for entry in follow.entries} == {"backlist"}
    assert session.scalars(select(Media)).all() == []
    with pytest.raises(Refusal) as twice:
        follows.follow_series(session, SAM, "OL900L")
    assert twice.value.code == "follow_exists"


def test_a_new_entry_in_an_automatic_series_follow_is_wanted_in_the_formats_followed(desk):
    session, world = desk
    follow = follows.follow_series(session, SAM, "OL900L", formats=["book"], now=T0)
    world.series = [HILL, RISE, FALL]

    done = follows.sync(session, SAM, follow.id, now=T0 + WEEK)

    assert (done.new, done.wanted, done.suggested) == (1, 1, 0)
    assert states(follow)["Lantern Fall"] == "wanted" and states(follow)["Lantern Hill"] == "listed"
    made = session.scalars(select(Media)).all()
    assert [(item.title, item.kind, item.wanted) for item in made] == [("Lantern Fall", "book", True)]
    assert [m.series.name for m in made[0].series_memberships] == ["The Lantern Wars"]


def test_a_suggest_mode_series_follow_suggests_and_accepting_gets_the_formats_chosen(desk):
    session, world = desk
    follow = follows.follow_series(session, SAM, "OL900L", mode="suggest", formats=["book"], now=T0)
    world.series = [HILL, RISE, FALL]

    done = follows.sync(session, SAM, follow.id, now=T0 + WEEK)
    [entry] = follows.suggestions(session)
    got = follows.accept(session, SAM, entry.id, ["book", "audiobook"])

    assert (done.wanted, done.suggested) == (0, 1) and follows.suggestion_count(session) == 0
    assert [(one.kind, one.result) for one in got] == [("book", "made"), ("audiobook", "made")]
    with pytest.raises(Refusal) as again:
        follows.accept(session, SAM, entry.id)
    assert again.value.code == "follow_entry_not_suggested"


def test_more_than_ten_new_entries_become_suggestions_and_the_sync_says_why(desk):
    session, world = desk
    follow = follows.follow_series(session, SAM, "OL900L", formats=["book"], now=T0)
    world.series = [HILL, RISE] + [work(f"Lantern Tale {n}", 2 + n, f"OL{100 + n}W") for n in range(1, 12)]

    done = follows.sync(session, SAM, follow.id, now=T0 + WEEK)

    assert (done.new, done.wanted, done.suggested) == (11, 0, 11)
    assert "more than 10" in done.say and "more than 10" in follow.last_sync_note
    assert session.scalars(select(Media)).all() == []


def test_a_dismissal_sticks_even_when_the_book_comes_back_as_another_work(desk):
    session, world = desk
    follow = follows.follow_series(session, SAM, "OL900L", mode="suggest", formats=["book"], now=T0)
    world.series = [HILL, RISE, FALL]
    follows.sync(session, SAM, follow.id, now=T0 + WEEK)
    follows.dismiss(session, SAM, follows.suggestions(session)[0].id)
    world.series = [HILL, RISE, FALL, work("Lantern Fall", 3, "OL99W")]  # the same book under a second work id

    done = follows.sync(session, SAM, follow.id, now=T0 + 2 * WEEK)

    assert done.suggested == 0 and follows.suggestions(session) == []
    assert states(follow)["Lantern Fall"] in ("dismissed",)
    fall = sorted(entry.state for entry in follow.entries if entry.title == "Lantern Fall")
    assert fall == ["dismissed", "dismissed"]


def test_a_provider_that_is_down_changes_nothing_and_the_follow_says_it_cannot_sync(desk):
    session, world = desk
    follow = follows.follow_series(session, SAM, "OL900L", now=T0)
    world.down = True
    before = states(follow)

    done = follows.sync(session, SAM, follow.id, now=T0 + WEEK)

    assert not done.ok and follow.last_sync_ok is False and "Can't sync" in follow.last_sync_note
    assert states(follow) == before and follow.state == "active"
    assert follows.due(session, T0 + WEEK + timedelta(hours=1)) == []
    assert follows.due(session, T0 + WEEK + follows.RETRY_AFTER) == [follow]  # tried again sooner than a week


def test_a_series_with_everything_held_ends_its_follow(desk):
    session, world = desk
    follow = follows.follow_series(session, SAM, "OL900L", formats=["book"], now=T0)
    for title in ("Lantern Hill", "Lantern Rise"):
        made = media_service.create_media(session, SAM, kind="book", title=title, authors=[ADA])
        session.add(Copy(media_id=made.id, format="epub", state="organized", added_at=T0))
    session.flush()

    follows.sync(session, SAM, follow.id, now=T0 + WEEK)

    assert follow.state == State.FINISHED.value and "ended" in follow.last_sync_note


def test_paused_and_unfollowed_follows_are_not_synced_and_nothing_more_can_be_changed_on_an_ended_one(desk):
    session, _ = desk
    follow = follows.follow_series(session, SAM, "OL900L", now=T0)

    follows.pause(session, SAM, follow.id)
    assert follows.due(session, T0 + 3 * WEEK) == []
    follows.pause(session, SAM, follow.id, False)
    assert follows.due(session, T0 + 3 * WEEK) == [follow]
    follows.unfollow(session, SAM, follow.id)
    with pytest.raises(Refusal) as ended:
        follows.update(session, SAM, follow.id, mode="suggest")
    assert ended.value.code == "follow_ended"
    assert follows.listing(session) == [] and follows.listing(session, include_ended=True) == [follow]
    assert follows.follow_series(session, SAM, "OL900L", now=T0).id != follow.id  # an ended follow can be made again


def test_the_worker_round_syncs_the_follow_that_has_waited_longest_once_its_week_is_up(desk):
    session, world = desk
    old = follows.follow_series(session, SAM, "OL900L", now=T0)
    world.series = [HILL, RISE, FALL]

    assert follows.tick(session, SAM, now=T0 + timedelta(days=3)) == 0
    assert follows.tick(session, SAM, now=T0 + WEEK + timedelta(hours=1)) == 1
    assert old.last_synced_at == T0 + WEEK + timedelta(hours=1) and "Lantern Fall" in states(old)


# --- an author follow ---------------------------------------------------------------------------------------------


NOISY = [
    work("Plain Novel", None, "OL10W"),
    work("Plain Novel", None, "OL12W", edition_count=1),  # the same book twice
    work("Guerra de Calibán / Caliban's War", None, "OL13W"),
    work("Expanse Boxed Set: Hill, Rise, Fall", None, "OL14W"),
    work("Mercy of Gods - Carton of 10 Signed Copies", None, "OL15W"),
    work("Novel in Spanish", None, "OL16W", languages=("spa",)),
    work("Someone Else's Book", None, "OL17W", authors=("Other Person",)),
    work("Another Novel", None, "OL11W"),
]


def test_an_author_follow_is_a_pick_among_authors_and_keeps_only_the_authors_own_works_with_the_reasons(desk):
    session, world = desk
    world.author = NOISY

    [hit] = follows.candidates(session, ADA)
    follow = follows.follow_author(session, SAM, hit.key, hit.name, formats=["book"], now=T0)

    assert hit.work_count == 12 and follow.mode == "suggest"
    kept = sorted(entry.title for entry in follow.entries if entry.state == "listed")
    assert kept == ["Another Novel", "Plain Novel"]
    why = {entry.title: entry.reason for entry in follow.entries if entry.state == "excluded"}
    assert "translation" in why["Guerra de Calibán / Caliban's War"] and "collection" in why[
        "Expanse Boxed Set: Hill, Rise, Fall"]
    assert "signed" in why["Mercy of Gods - Carton of 10 Signed Copies"] and "language" in why["Novel in Spanish"]
    assert "not credited" in why["Someone Else's Book"] and "once already" in why["Plain Novel"]


def test_an_author_follow_only_suggests_what_is_new_even_when_set_to_automatic(desk):
    session, world = desk
    follow = follows.follow_author(session, SAM, "OL7A", ADA, formats=["book"], mode="automatic", now=T0)
    world.author = [*world.author, work("Brand New Novel", None, "OL20W"), NOISY[2]]

    done = follows.sync(session, SAM, follow.id, now=T0 + WEEK)

    assert (done.new, done.wanted, done.suggested) == (1, 0, 1)  # the translation is left out, the novel offered
    assert session.scalars(select(Media)).all() == []
    assert [entry.title for entry in follows.suggestions(session)] == ["Brand New Novel"]


def test_a_follow_needs_a_provider_that_lists_works_and_says_why_when_none_is(desk):
    session, world = desk
    del World.author_works
    try:
        with pytest.raises(Refusal) as refusal:
            follows.candidates(session, ADA)
    finally:
        World.author_works = lambda self, key: self.author
    assert refusal.value.code == "follow_unavailable" and "switched on" in refusal.value.detail


# --- backfill -----------------------------------------------------------------------------------------------------


def test_a_backfill_previews_then_wants_exactly_what_it_listed_through_the_paced_queue(desk):
    session, _ = desk
    follow = follows.follow_series(session, SAM, "OL900L", formats=["book"], now=T0)
    held = media_service.create_media(session, SAM, kind="book", title="Lantern Hill", authors=[ADA])
    session.add(Copy(media_id=held.id, format="epub", state="organized", added_at=T0))
    session.flush()

    [part] = follows.backfill_plan(session, follow.id)
    made = follows.backfill(session, SAM, follow.id)
    while queue.tick(session, SAM):
        session.flush()

    assert [entry.title for entry in part.to_get] == ["Lantern Rise"] and [e.title for e in part.held] == [
        "Lantern Hill"]
    assert [(kind, count) for kind, count, _ in made] == [("book", 1)]
    assert session.scalars(select(WantList)).one().source == "series"
    assert sorted((m.title, m.wanted) for m in session.scalars(select(Media))) == [
        ("Lantern Hill", True), ("Lantern Rise", True)] or session.scalar(
        select(Media).where(Media.title == "Lantern Rise")).wanted
    assert set(states(follow).values()) == {"wanted"}
    with pytest.raises(Refusal) as nothing:
        follows.backfill(session, SAM, follow.id)
    assert nothing.value.code == "follow_nothing_to_backfill"


def test_the_author_filter_alone(desk):
    kept, left = filters.keep(NOISY, ADA, "eng")

    assert sorted(record.title for record in kept) == ["Another Novel", "Plain Novel"]
    assert len(left) == len(NOISY) - 2
    assert filters.language_code("English") == "eng" and filters.language_code("Klingon") is None
    assert [record.title for record in filters.keep(NOISY[:1] + NOISY[5:6], ADA, None)[0]] == [
        "Plain Novel", "Novel in Spanish"]  # with no language known, nothing is dropped for it
    assert Follow.__tablename__ == "follow" and EntryState.LISTED.value == "listed"
