"""Confirming a want list, the paced queue and resolving what is left (#217, spec 4.7)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from libraryassembler import workers
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import dropfolder
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Media
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import service as metadata
from libraryassembler.provenance import Activity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.wantlists import matching, queue, service
from sqlalchemy import select

from test_wantlist_match import (DUNE, DUNE_MESSIAH, DUNE_TWO, KINGS, WORDS, Fake, FakeAudio, buckets)

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
EVE = Acting(Actor.member(3, "Eve"), Role.MEMBER, Through.WEB, 3)
LIB = Acting(Actor.library("test"), Role.MEMBER, Through.BACKGROUND, None)
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def world(make_ready_app):
    app = make_ready_app("wantqueue")
    books = Fake(KINGS, WORDS, DUNE, DUNE_TWO, DUNE_MESSIAH)
    app.extensions[metadata.EXTENSION_KEY] = [books, FakeAudio()]
    session = get_session_factory(app)()

    class World:
        pass

    w = World()
    w.app, w.session, w.books = app, session, books
    with app.app_context():
        yield w
    session.rollback()
    session.close()


def matched(w, text, kind="book"):
    made = service.create_from_text(w.session, SAM, kind, text)
    while matching.tick(w.session, LIB, now=NOW):
        pass
    return made


def rounds(w, now=NOW):
    done = []
    while True:
        count = queue.tick(w.session, LIB, now=now)
        if not count:
            return done
        done.append(count)


# --- confirming -----------------------------------------------------------------------------


def test_nothing_is_wanted_until_a_confirmation_and_then_only_what_was_matched(world):
    made = matched(world, "9780765326355\nWords of Radiance - Brandon Sanderson\nNonexistent Book - Nobody Zed")

    assert world.session.scalars(select(Media)).all() == []  # matching wants nothing
    queued = queue.confirm(world.session, SAM, made.id, now=NOW)

    assert queued == 2 and made.state == "confirmed" and (made.confirmed_by, made.confirmed_by_id) == ("Sam", 2)
    assert buckets(made) == [("matched", "queued"), ("matched", "queued"), ("unmatched", "open")]
    assert world.session.scalars(select(Media)).all() == []  # a queue is not a want


def test_confirming_is_refused_while_matching_and_with_nothing_matched_and_after_a_list_is_closed(world):
    pending = service.create_from_text(world.session, SAM, "book", "Words of Radiance - Brandon Sanderson")
    with pytest.raises(Refusal) as early:
        queue.confirm(world.session, SAM, pending.id)
    nothing = matched(world, "Nonexistent Book - Nobody Zed")
    with pytest.raises(Refusal) as none:
        queue.confirm(world.session, SAM, nothing.id)
    queue.discard_list(world.session, SAM, nothing.id)
    with pytest.raises(Refusal) as closed:
        queue.confirm(world.session, SAM, nothing.id)

    codes = (early.value.code, none.value.code, closed.value.code)
    assert codes == ("wantlist_still_matching", "wantlist_nothing_matched", "wantlist_closed")
    assert "has not looked at 1 of the entries" in early.value.detail


# --- the paced queue -----------------------------------------------------------------------------


def test_the_queue_wants_a_few_in_list_order_per_round_crediting_the_member_who_confirmed(world):
    text = "\n".join(["9780765326355", "Words of Radiance - Brandon Sanderson"] + ["Dune - Frank Herbert"] * 0)
    made = matched(world, text + "\n9780765365279")
    queue.confirm(world.session, EVE, made.id, now=NOW)
    first = queue.tick(world.session, LIB, now=NOW)

    assert first == 3 and [e.state for e in made.entries] == ["done"] * 3
    titles = [m.title for m in world.session.scalars(select(Media).order_by(Media.id))]
    assert titles == ["The Way of Kings", "Words of Radiance"]  # in list order; the repeat found the same media
    assert all(m.wanted and m.unverified for m in world.session.scalars(select(Media)))
    who = {a.responsible.name for a in history.media_history(world.session, 1).items}
    assert who == {"Eve"}  # credited to the member who confirmed, not the worker
    assert made.state == "done"


def test_a_long_list_is_wanted_five_at_a_time_and_a_restart_half_way_loses_nothing(world):
    lines = [f"Book {n} - Writer Number{n}" for n in range(12)]
    made = service.create_from_text(world.session, SAM, "book", "\n".join(lines))
    for entry in made.entries:  # (matched by hand: the pace of matching is #216's test)
        matching._put(entry, matching.Bucket.MATCHED, NOW, candidates=[
            matching.Record("Fake Library", entry.title, [entry.authors],
                            identifiers=[("openlibrary", f"OL{entry.position}W")])])
    made.state = "review"
    queue.confirm(world.session, SAM, made.id, now=NOW)
    world.session.commit()

    assert queue.tick(world.session, LIB, now=NOW) == 5
    world.session.commit()
    world.session.expire_all()
    fresh = get_session_factory(world.app)()
    try:
        left = [(e.position, e.state) for e in fresh.get(service.WantList, made.id).entries if e.state == "queued"]
        assert [position for position, _ in left] == list(range(6, 13))  # the first five, and only they, are done
        assert queue.tick(fresh, LIB, now=NOW) == 5 and queue.tick(fresh, LIB, now=NOW) == 2
        assert fresh.get(service.WantList, made.id).state == "done"
        assert fresh.scalar(select(Media.id).where(Media.title == "Book 11")) is not None
    finally:
        fresh.rollback()
        fresh.close()


def test_an_entry_that_became_held_or_wanted_while_it_waited_is_not_wanted_again(world):
    made = matched(world, "9780765326355\n9780765365279")
    queue.confirm(world.session, SAM, made.id, now=NOW)
    held = media_service.create_media(world.session, SAM, kind="book", title="The Way of Kings",
                                      authors="Brandon Sanderson", identifier_pairs=[("isbn", "9780765326355")])
    world.session.add(Copy(media_id=held.id, format="epub", state="organized", added_at=NOW))
    media_service.create_media(world.session, SAM, kind="book", title="Words of Radiance",
                               authors="Brandon Sanderson", identifier_pairs=[("isbn", "9780765365279")], wanted=True)
    world.session.flush()

    queue.tick(world.session, LIB, now=NOW)

    assert [(e.bucket, e.state) for e in made.entries] == [("held", "done"), ("wanted", "done")]
    assert held.wanted is False and len(world.session.scalars(select(Media)).all()) == 2


def test_an_existing_media_that_was_matched_is_made_wanted_not_duplicated(world):
    idle = media_service.create_media(world.session, SAM, kind="book", title="Dune", authors="Frank Herbert")
    made = matched(world, "Dune by Frank Herbert")
    assert made.entries[0].media_id == idle.id and made.entries[0].bucket == "matched"

    queue.confirm(world.session, SAM, made.id, now=NOW)
    queue.tick(world.session, LIB, now=NOW)

    assert idle.wanted is True and len(world.session.scalars(select(Media)).all()) == 1


# --- resolving -----------------------------------------------------------------------------


def test_choosing_a_candidate_of_an_ambiguous_entry_matches_it_and_it_joins_the_next_confirmation(world):
    made = matched(world, "Dune - Frank Herbert\nWords of Radiance - Brandon Sanderson")
    queue.confirm(world.session, SAM, made.id, now=NOW)
    queue.tick(world.session, LIB, now=NOW)
    ambiguous = made.entries[0]
    assert (ambiguous.bucket, ambiguous.state, made.state) == ("ambiguous", "open", "confirmed")

    queue.choose(world.session, SAM, made.id, ambiguous.id, 1, now=NOW)
    assert (ambiguous.bucket, ambiguous.state, ambiguous.candidates[0]["identifiers"][0][1]) == (
        "matched", "open", "9780593099322")
    assert queue.confirm(world.session, SAM, made.id, now=NOW) == 1
    queue.tick(world.session, LIB, now=NOW)

    assert ambiguous.state == "done" and made.state == "done"
    assert [m.title for m in world.session.scalars(select(Media).order_by(Media.id))] == [
        "Words of Radiance", "Dune"]


def test_choosing_refuses_a_number_out_of_range_and_an_entry_that_is_not_open_for_it(world):
    made = matched(world, "Dune - Frank Herbert\nWords of Radiance - Brandon Sanderson")
    ambiguous, fine = made.entries

    with pytest.raises(Refusal) as range_:
        queue.choose(world.session, SAM, made.id, ambiguous.id, 7)
    with pytest.raises(Refusal) as wrong:
        queue.choose(world.session, SAM, made.id, fine.id, 0)
    with pytest.raises(Refusal) as other_list:
        queue.choose(world.session, SAM, made.id + 5, ambiguous.id, 0)
    with pytest.raises(Refusal) as missing:
        queue.discard(world.session, SAM, made.id, 9999)

    assert (range_.value.code, wrong.value.code, other_list.value.code, missing.value.code) == (
        "want_entry_no_candidate", "want_entry_not_open", "wantlist_not_found", "want_entry_not_found")


def test_add_anyway_always_works_it_makes_an_unverified_media_and_wants_it_now(world):
    made = matched(world, "Nonexistent Book - Nobody Zed\n9780306406157\nnot an isbn 123 4")

    by_title = queue.add_anyway(world.session, SAM, made.id, made.entries[0].id, now=NOW)
    by_isbn = queue.add_anyway(world.session, SAM, made.id, made.entries[1].id, now=NOW)

    one, two = world.session.scalars(select(Media).order_by(Media.id))
    assert (one.title, one.authors, one.wanted, one.unverified) == ("Nonexistent Book", "Nobody Zed", True, True)
    assert (two.title, [i.value for i in two.identifiers]) == ("ISBN 9780306406157", ["9780306406157"])
    assert (by_title.state, by_title.media_id, by_isbn.media_id) == ("done", one.id, two.id)
    assert made.state == "review" and made.entries[2].state == "open"
    with pytest.raises(Refusal) as again:
        queue.add_anyway(world.session, SAM, made.id, made.entries[0].id)
    assert again.value.code == "want_entry_not_open"


def test_add_anyway_for_an_audiobook_by_title_the_case_hardcover_is_for(world):
    made = matched(world, "The Way of Kings - Brandon Sanderson", kind="audiobook")
    assert made.entries[0].bucket == "unverifiable"

    queue.add_anyway(world.session, SAM, made.id, made.entries[0].id, now=NOW)

    media = world.session.scalars(select(Media)).one()
    assert (media.kind, media.wanted, media.unverified) == ("audiobook", True, True)


def test_an_unreadable_line_with_nothing_to_make_a_book_of_cannot_be_added_anyway(world):
    made = service.create_from_text(world.session, SAM, "book", "https://example.com/book")

    with pytest.raises(Refusal) as caught:
        queue.add_anyway(world.session, SAM, made.id, made.entries[0].id)

    assert caught.value.code == "want_entry_nothing_to_add"


def test_correcting_a_line_reads_and_matches_it_again(world):
    made = matched(world, "9780765326350\nNonexistent Book - Nobody Zed")
    bad, nothing = made.entries
    assert (bad.bucket, nothing.bucket) == ("unparseable", "unmatched")

    queue.rematch(world.session, SAM, made.id, bad.id, text="9780765326355")
    queue.rematch(world.session, SAM, made.id, nothing.id, text="Words of Radiance - Brandon Sanderson")

    assert made.state == "matching" and [e.bucket for e in made.entries] == ["pending", "pending"]
    while matching.tick(world.session, LIB, now=NOW):
        pass
    assert [e.bucket for e in made.entries] == ["matched", "matched"] and made.state == "review"
    assert made.entries[0].raw == "9780765326355"
    with pytest.raises(Refusal) as matched_already:  # a matched entry is not matched again
        queue.rematch(world.session, SAM, made.id, made.entries[0].id)
    assert matched_already.value.code == "want_entry_not_open"


def test_what_changed_since_the_page_was_drawn_is_refused_not_applied_twice(world):
    made = matched(world, "Dune - Frank Herbert\nNonexistent Book - Nobody Zed")
    ambiguous, unmatched = made.entries
    queue.discard(world.session, SAM, made.id, ambiguous.id)

    for action in (lambda: queue.choose(world.session, SAM, made.id, ambiguous.id, 0),
                   lambda: queue.add_anyway(world.session, SAM, made.id, ambiguous.id),
                   lambda: queue.discard(world.session, SAM, made.id, ambiguous.id)):
        with pytest.raises(Refusal) as caught:
            action()
        assert caught.value.code == "want_entry_not_open"
    queue.add_anyway(world.session, SAM, made.id, unmatched.id)
    with pytest.raises(Refusal):
        queue.add_anyway(world.session, SAM, made.id, unmatched.id)  # it was done a moment ago
    assert len(world.session.scalars(select(Media)).all()) == 1


# --- a list's life ---------------------------------------------------------------------------------------


def test_a_list_is_done_only_when_nothing_is_open_and_a_discarded_one_keeps_what_was_wanted(world):
    made = matched(world, "9780765326355\nNonexistent Book - Nobody Zed")
    queue.confirm(world.session, SAM, made.id, now=NOW)
    queue.tick(world.session, LIB, now=NOW)
    assert made.state == "confirmed"  # the unmatched entry is still open

    queue.discard(world.session, SAM, made.id, made.entries[1].id, now=NOW)

    assert made.state == "done" and service.open_count(world.session, made.id) == 0
    other = matched(world, "Nonexistent Book - Nobody Zed")
    queue.discard_list(world.session, SAM, other.id, now=NOW)
    assert (other.state, other.entries[0].state) == ("discarded", "discarded")
    with pytest.raises(Refusal) as closed:
        queue.discard(world.session, SAM, other.id, other.entries[0].id)
    assert closed.value.code == "wantlist_closed"
    assert world.session.scalars(select(Media)).one().wanted is True


def test_every_step_is_an_activity_in_history_credited_to_the_member(world):
    made = matched(world, "9780765326355")
    queue.confirm(world.session, SAM, made.id, now=NOW)
    queue.tick(world.session, LIB, now=NOW)

    steps = [e.attributes["step"] for e in world.session.scalars(
        select(history.Entity).where(history.Entity.kind == "wantlist").order_by(history.Entity.id))]
    assert steps == ["created", "confirmed", "done"]
    kinds = {a.kind for a in world.session.scalars(select(Activity))}
    assert "wantlist" in kinds


def test_the_worker_runs_the_queue_each_round_and_survives_a_round_that_fails(world, monkeypatch):
    made = matched(world, "9780765326355")
    queue.confirm(world.session, SAM, made.id, now=NOW)
    world.session.commit()
    watcher = dropfolder.Watcher()

    done = workers.tick(world.app, watcher, 0, wall=NOW)

    assert done["queued"] == 1
    monkeypatch.setattr(queue, "tick", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert workers.tick(world.app, watcher, 31, wall=NOW)["queued"] == 0
    world.session.expire_all()
    assert world.session.scalars(select(Media)).one().wanted is True
