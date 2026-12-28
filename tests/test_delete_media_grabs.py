# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""Deleting a wanted book stops a running download and leaves nothing of it in the Wanted list (EJ, 28 Dec)."""
from __future__ import annotations

from libraryassembler.library import delete
from libraryassembler.library.models import Media
from libraryassembler.retrieval import judge
from libraryassembler.retrieval.models import Grab, SearchStatus
from sqlalchemy import func, select

from test_grabs import isolated, tick, the_grab, world
from test_placement import ADMIN
from test_recycle import library


def test_a_wanted_book_leaves_the_wanted_list_and_a_running_download_is_stopped_not_blocklisted(world):
    tick(world)
    grab = the_grab(world)
    assert grab.state == "grabbed" and world.media.wanted
    media_id, handle = world.media.id, grab.handle

    delete.delete_media(world.session, ADMIN, media_id)
    world.session.flush()

    assert world.session.get(Media, media_id) is None
    assert world.session.scalar(select(func.count()).select_from(Grab)) == 0
    assert world.session.get(SearchStatus, media_id) is None
    assert handle in [removed[0] for removed in world.usenet_fake.removed]
    assert judge.blocklist(world.session) == []
