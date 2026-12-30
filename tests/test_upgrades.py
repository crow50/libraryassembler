# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""Replacing a copy with a better one (#264): only the format counts, "Find a better copy" and the automatic "upgrade
until" setting (off by default), the old copy going to the recycle area only after the new one is organized, and an
unasked arrival that matches a held book waiting in review with replace, keep both or leave out."""
from __future__ import annotations

import pytest
from libraryassembler.ingestion import recycle, review
from libraryassembler.ingestion.models import Item
from libraryassembler.library.models import Copy, Media, RecycledCopy
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval import grabs, judge, wanted
from libraryassembler.settings import service as settings
from sqlalchemy import select

from test_grabs import NAME, Indexer, import_it, isolated, item, rss, tick, the_grab, world
from test_identification import epub
from test_placement import ADMIN, KINGS, SAM, SANDERSON, arrive
from test_recycle import library

@pytest.fixture(autouse=True)
def in_the_app(library):
    """The worker runs the services inside the application; so do these tests."""
    with library[0].app_context():
        yield


BETTER = "Brandon Sanderson - The Way of Kings [azw3]"
LISTED = ["azw3", "epub"]  # azw3 ranks above epub


def feed(world):
    world.feed = Indexer(**{"usenet.example": rss(item(BETTER, "better"), item(NAME, "same"))})


def hold_an_epub(world):
    """The wanted book, now held as an epub (a real, placed copy), with azw3 ranked above it."""
    settings.change(world.session, ADMIN, {"books_formats": LISTED})
    arrival = arrive(world.session, "book", {"kings.epub": epub(KINGS, (SANDERSON,))})
    world.session.refresh(world.media)
    copy = world.media.copies[0]
    assert copy.format == "epub" and arrival.items[0].state == "organized"
    return copy


def test_only_the_format_counts_and_a_release_that_names_none_is_not_known_to_be_better():
    assert judge.is_upgrade("azw3", "epub", LISTED) and not judge.is_upgrade("epub", "epub", LISTED)
    assert not judge.is_upgrade("epub", "azw3", LISTED) and not judge.is_upgrade(None, "epub", LISTED)
    assert not judge.is_upgrade("mobi", "epub", LISTED)  # not on the list at all
    assert judge.is_upgrade("epub", None, LISTED)


def test_the_release_list_marks_the_upgrades_and_a_search_for_a_better_copy_accepts_only_those(world):
    copy = hold_an_epub(world)
    feed(world)

    plain = wanted.interactive(world.session, ADMIN, world.media.id, transport=world.feed)
    better = wanted.interactive(world.session, ADMIN, world.media.id, transport=world.feed, replace_copy_id=copy.id)

    assert {row.release.title: row.upgrade for row in plain.rows} == {BETTER: True, NAME: False}
    assert [row.release.title for row in better.rows if row.judged.accepted] == [BETTER]
    same = next(row for row in better.rows if row.release.title == NAME)
    assert same.judged.rejection.code == "release_not_an_upgrade" and "no higher" in same.verdict
    assert next(row for row in better.rows if row.release.title == BETTER).verdict.endswith("held")


def test_picking_an_upgrade_grabs_it_to_replace_and_a_release_that_is_no_better_is_refused(world):
    copy = hold_an_epub(world)
    feed(world)
    rows = wanted.interactive(world.session, ADMIN, world.media.id, transport=world.feed, replace_copy_id=copy.id).rows
    good = next(row.release.id for row in rows if row.release.title == BETTER)
    bad = next(row.release.id for row in rows if row.release.title == NAME)

    with pytest.raises(Refusal) as refused:
        wanted.pick(world.session, ADMIN, world.media.id, bad, replace_copy_id=copy.id)
    grab = wanted.pick(world.session, ADMIN, world.media.id, good, replace_copy_id=copy.id)

    assert refused.value.code == "release_not_an_upgrade"
    assert (grab.intent, grab.target_copy_id) == ("replace", copy.id)
    with pytest.raises(Refusal) as stranger:
        wanted.interactive(world.session, ADMIN, world.media.id, replace_copy_id=999)
    assert stranger.value.code == "copy_not_found"


def test_the_old_copy_goes_to_the_recycle_area_only_after_the_new_one_is_organized(world):
    copy = hold_an_epub(world)
    feed(world)
    rows = wanted.interactive(world.session, ADMIN, world.media.id, transport=world.feed, replace_copy_id=copy.id).rows
    grab = wanted.pick(world.session, ADMIN, world.media.id, next(r.release.id for r in rows if r.release.title ==
                                                                  BETTER), replace_copy_id=copy.id)
    folder = world.complete / "Better"
    folder.mkdir()
    (folder / "The Way of Kings.epub").write_bytes(epub(KINGS, (SANDERSON,), extra="<dc:description>azw3</dc:description>"))
    world.usenet_fake.finish(grab.handle, "/downloads/complete/Better")

    tick(world, 1)  # downloaded and identified: the new copy is not filed yet
    assert grab.state == "downloaded" and world.session.get(Copy, copy.id) is not None
    import_it(world, 2)  # filed: now the old copy is recycled and the grab is imported

    world.session.refresh(world.media)
    assert world.session.get(Copy, copy.id) is None
    assert len(world.media.copies) == 1 and world.media.copies[0].id != copy.id
    recycled = world.session.scalars(select(RecycledCopy)).all()
    assert [one.copy_id for one in recycled] == [copy.id] and recycled[0].state == "recycled"
    assert grab.state in ("imported", "done")
    restored = recycle.restore(world.session, ADMIN, recycled[0].id)  # and it can be brought back
    assert restored is not None


def test_a_replacement_filed_as_another_book_does_not_recycle_the_held_copy(world):
    held = hold_an_epub(world)
    feed(world)
    rows = wanted.interactive(world.session, ADMIN, world.media.id, transport=world.feed, replace_copy_id=held.id).rows
    better = next(row.release for row in rows if row.release.title == BETTER)
    grab = wanted.pick(world.session, ADMIN, world.media.id, better.id, replace_copy_id=held.id)
    (world.complete / "unknown.azw3").write_bytes(b"no metadata")
    world.usenet_fake.finish(grab.handle, "/downloads/complete/unknown.azw3")
    tick(world, 1)
    waiting = world.session.scalar(select(Item).where(Item.arrival_id == grab.arrival_id))
    assert waiting.state == "in_review"
    review.enter(world.session, ADMIN, waiting.id, "Elantris", SANDERSON)

    tick(world, 2)

    assert waiting.state == "organized" and waiting.media_id != world.media.id
    assert grab.state == "failed" and world.session.get(Copy, held.id) is not None
    assert not world.session.scalars(select(RecycledCopy)).all()


def test_upgrade_until_is_off_by_default_and_must_be_a_format_on_the_kinds_own_list(world):
    assert settings.get(world.session, "books_upgrade_until") is None
    with pytest.raises(Refusal) as refused:
        settings.change(world.session, ADMIN, {"books_upgrade_until": "doc"})
    assert refused.value.code == "setting_invalid" and "azw3" in refused.value.detail
    settings.change(world.session, ADMIN, {"books_formats": LISTED, "books_upgrade_until": "azw3"})
    assert settings.get(world.session, "books_upgrade_until") == "azw3"


def test_with_the_setting_on_a_held_media_below_it_is_searched_and_upgraded_and_one_at_it_is_left_alone(world):
    copy = hold_an_epub(world)
    feed(world)
    assert world.media not in grabs.due(world.session, world.feed and grabs.datetime.now(grabs.timezone.utc))  # off

    settings.change(world.session, ADMIN, {"books_upgrade_until": "azw3"})
    assert world.media in grabs.due(world.session, grabs.datetime.now(grabs.timezone.utc))
    done = tick(world)

    grab = the_grab(world)
    assert done["grabbed"] == 1 and grab.release.title == BETTER
    assert (grab.intent, grab.target_copy_id) == ("replace", copy.id)  # the same release as `NAME` is no upgrade

    settings.change(world.session, ADMIN, {"books_upgrade_until": "epub"})  # the held epub is at it: done
    grab.state = "cancelled"
    world.session.flush()
    assert world.media not in grabs.due(world.session, grabs.datetime.now(grabs.timezone.utc))


# --- an unasked arrival that matches a held book ---------------------------------------------------------------------


def test_an_unasked_upload_of_a_held_book_waits_in_review_and_replace_recycles_the_held_copy_after_it_is_filed(library):
    app, session, tmp = library
    first = arrive(session, "book", {"kings.epub": epub(KINGS, (SANDERSON,))}).items[0]
    held_copy = first.copy_id
    again = arrive(session, "book", {"better.epub": epub(KINGS, (SANDERSON,), extra="<dc:description>x</dc:description>")}
                   ).items[0]
    session.flush()

    assert (again.state, again.reason_code) == ("in_review", "review_held_media")
    assert "already holds" in review.view(session, ADMIN, again.id).reason
    done = review.replace(session, SAM, again.id)

    assert done.state == "organized" and done.copy_id != held_copy
    assert session.get(Copy, held_copy) is None
    assert [one.copy_id for one in session.scalars(select(RecycledCopy))] == [held_copy]
    assert session.get(Media, done.media_id).copies[0].id == done.copy_id


def test_a_member_who_may_not_remove_the_held_copy_cannot_replace_it_and_nothing_changes(library):
    app, session, tmp = library
    from libraryassembler.members import Acting, Role
    from libraryassembler.provenance.recording import Actor
    from libraryassembler.provenance.vocabulary import Through

    first = arrive(session, "book", {"kings.epub": epub(KINGS, (SANDERSON,))}).items[0]
    again = arrive(session, "book", {"b.epub": epub(KINGS, (SANDERSON,), extra="<dc:description>y</dc:description>")}
                   ).items[0]
    stranger = Acting(Actor.member(9, "Eve"), Role.MEMBER, Through.WEB, 9)

    with pytest.raises(Refusal) as refused:
        review.replace(session, stranger, again.id)

    assert refused.value.code == "recycle_admin_only"
    assert session.get(Item, again.id).state == "in_review" and session.get(Copy, first.copy_id) is not None
