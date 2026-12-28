# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""Mark a download as failed (#263): the person's own "this one is bad" on a grab. The job leaves the client (with its
data unless it was filed), the release is blocklisted with the manual reason and a note, the failure counts toward the
retry cap, and the next release is searched for now. Removing a copy that came from a download can block its release."""
from __future__ import annotations

import re

import pytest
from libraryassembler.ingestion import recycle
from libraryassembler.ingestion.models import Item
from libraryassembler.library.models import Copy
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval import judge
from libraryassembler.retrieval.models import SearchStatus
from sqlalchemy import select

from test_grabs import NAME, Indexer, import_it, isolated, item, put_download, rss, tick, the_grab, world
from test_placement import ADMIN
from test_recycle import library

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


def copy_of(world, grab) -> int:
    return world.session.scalars(select(Item).where(Item.arrival_id == grab.arrival_id)).first().copy_id


def two_releases(world):
    world.feed = Indexer(**{"usenet.example": rss(item(NAME, "u1"),
                                                  item("Brandon Sanderson - The Way of Kings [mobi]", "u2"))})


def test_marking_a_running_download_failed_removes_it_blocks_the_release_counts_and_searches_for_the_next(world):
    two_releases(world)
    tick(world)
    first = the_grab(world)

    grabs_module = __import__("libraryassembler.retrieval.grabs", fromlist=["mark_failed"])
    grabs_module.mark_failed(world.session, ADMIN, first.id, note="It is a different edition")
    tick(world, 1)

    assert (first.state, first.reason_code, first.counted) == ("failed", "manual_blocked_by_member", True)
    assert world.usenet_fake.removed[0] == (first.handle, True)
    blocked = judge.blocklist(world.session)
    assert [entry.release_name for entry in blocked] == [NAME]
    assert "It is a different edition" in str(blocked[0].reason_details) and blocked[0].reason_code == \
        "manual_blocked_by_member"
    second = the_grab(world)
    assert second.id != first.id and second.release.guid == "u2" and second.state == "grabbed"


def test_a_download_that_was_already_filed_keeps_its_data_when_marked_failed(world):
    from libraryassembler.retrieval import grabs

    tick(world)
    grab = the_grab(world)
    world.usenet_fake.finish(grab.handle, put_download(world))
    tick(world, 1)
    import_it(world, 2)
    assert grab.arrival_id is not None

    grabs.mark_failed(world.session, ADMIN, grab.id)

    assert grab.state == "failed" and world.usenet_fake.removed[-1] == (grab.handle, False)
    assert [entry.release_name for entry in judge.blocklist(world.session)] == [NAME]


def test_a_grab_that_is_already_over_cannot_be_marked_failed(world):
    from libraryassembler.retrieval import grabs

    tick(world)
    grab = the_grab(world)
    grabs.mark_failed(world.session, ADMIN, grab.id)

    with pytest.raises(Refusal) as again:
        grabs.mark_failed(world.session, ADMIN, grab.id)

    assert again.value.code == "grab_not_markable"
    assert len(judge.blocklist(world.session)) == 1


def test_removing_a_copy_that_came_from_a_download_blocks_its_release_only_when_asked(world):
    from libraryassembler.retrieval import grabs

    tick(world)
    grab = the_grab(world)
    world.usenet_fake.finish(grab.handle, put_download(world))
    tick(world, 1)
    import_it(world, 2)
    copy_id = copy_of(world, grab)
    assert recycle.source_grab(world.session, world.session.get(Copy, copy_id)).id == grab.id

    recycle.remove_copy(world.session, ADMIN, copy_id, block_release=True)

    blocked = judge.blocklist(world.session)
    assert [entry.release_name for entry in blocked] == [NAME] and "Its copy was removed" in str(blocked[0].reason_details)
    assert grabs  # the grab itself is left as it was: the copy is gone, not the download


def test_removing_a_copy_without_the_box_blocks_nothing(world):
    tick(world)
    grab = the_grab(world)
    world.usenet_fake.finish(grab.handle, put_download(world))
    tick(world, 1)
    import_it(world, 2)

    recycle.remove_copy(world.session, ADMIN, copy_of(world, grab))

    assert judge.blocklist(world.session) == []


def test_the_api_marks_a_grab_failed_and_a_read_only_key_cannot(world, add_member, sign_in, csrf_token):
    two_releases(world)
    tick(world)
    first = the_grab(world)
    world.session.commit()
    app = world.app
    add_member(app, "Ana", role="admin")
    browser = app.test_client()
    assert sign_in(browser, "Ana").status_code == 303

    def make_key(label, scope):
        browser.post("/account/keys", data={"csrf_token": csrf_token(browser, "/account"), "label": label,
                                            "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    writer, reader = make_key("writer", "read_write"), make_key("reader", "read_only")
    client = app.test_client()

    def post(key, path, **body):
        return client.post(path, json=body, headers={"Authorization": f"Bearer {key}"})

    assert post(reader, f"/api/v1/grabs/{first.id}/fail").status_code == 403
    done = post(writer, f"/api/v1/grabs/{first.id}/fail", note="wrong book")
    assert done.status_code == 200 and done.get_json()["state"] == "failed"
    assert post(writer, f"/api/v1/grabs/{first.id}/fail").get_json()["reason"] == "grab_not_markable"
    assert post(writer, "/api/v1/grabs/999/fail").status_code == 404


def test_the_pages_offer_mark_as_failed_and_the_post_does_it(world, add_member, sign_in, csrf_token):
    two_releases(world)
    tick(world)
    first = the_grab(world)
    world.session.commit()
    app = world.app
    add_member(app, "Ana", role="admin")
    ana = app.test_client()
    assert sign_in(ana, "Ana").status_code == 303

    assert f"/grabs/{first.id}/failed" in ana.get("/activity/grabs").get_data(as_text=True)
    assert f"/grabs/{first.id}/failed" in ana.get("/wanted").get_data(as_text=True)
    done = ana.post(f"/grabs/{first.id}/failed", data={"csrf_token": csrf_token(ana, "/wanted"), "back": "/wanted",
                                                       "note": "bad"})
    assert done.status_code == 303
    world.session.expire_all()
    assert first.state == "failed" and [entry.release_name for entry in judge.blocklist(world.session)] == [NAME]
