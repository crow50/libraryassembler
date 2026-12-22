"""Paging: one cursor helper, 50 by default, 200 at most, on a stable sort (docs/api.md).

These tests use a throwaway table through SQLAlchemy Core, so they run on whichever engine the suite is on.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.api import paging
from libraryassembler.api.problems import InvalidRequest
from libraryassembler.api.schemas import DEFAULT_LIMIT, MAX_LIMIT, PageParams
from libraryassembler.database import get_engine, session_scope
from pydantic import ValidationError
from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, insert, select

metadata = MetaData()
things = Table(
    "things", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(40), nullable=False),
    Column("added", DateTime(timezone=True), nullable=False),
)
EPOCH = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def table(app):
    metadata.create_all(get_engine(app))
    yield things
    metadata.drop_all(get_engine(app))


def fill(app, names, *, start_id=1):
    with session_scope(app) as session:
        session.execute(insert(things), [
            {"id": start_id + i, "name": name, "added": EPOCH + timedelta(minutes=i)} for i, name in enumerate(names)
        ])


def walk(app, params_for, order_by, *, limit, descending=False):
    """Read every page; return the names page by page."""
    pages, cursor = [], None
    while True:
        with session_scope(app) as session:
            rows, cursor = paging.paginate(session, select(things), order_by, PageParams(limit=limit, cursor=cursor),
                                           descending=descending)
            pages.append([row.name for row in rows])
        if cursor is None:
            return pages


# --- the limits ---------------------------------------------------------------------------------------------------


def test_a_page_is_50_items_by_default_and_200_at_most():
    assert (DEFAULT_LIMIT, MAX_LIMIT) == (50, 200)
    assert PageParams().limit == 50
    assert PageParams(limit=200).limit == 200


@pytest.mark.parametrize("limit", [0, -1, 201, 1000])
def test_a_limit_outside_one_to_two_hundred_is_refused(limit):
    with pytest.raises(ValidationError):
        PageParams(limit=limit)


def test_the_default_page_holds_50_and_points_at_the_rest(app, table):
    fill(app, [f"thing {i:03}" for i in range(120)])

    with session_scope(app) as session:
        rows, cursor = paging.paginate(session, select(things), [things.c.id], PageParams())

    assert len(rows) == 50
    assert cursor is not None


# --- walking the pages --------------------------------------------------------------------------------------------


def test_walking_the_pages_gives_every_row_once_in_order(app, table):
    names = [f"thing {i:03}" for i in range(23)]
    fill(app, names)

    pages = walk(app, None, [things.c.id], limit=5)

    assert [len(page) for page in pages] == [5, 5, 5, 5, 3]
    assert [name for page in pages for name in page] == names


def test_the_last_page_has_no_cursor_even_when_it_is_exactly_full(app, table):
    fill(app, [f"thing {i}" for i in range(10)])

    pages = walk(app, None, [things.c.id], limit=5)

    assert [len(page) for page in pages] == [5, 5]


def test_an_empty_list_is_one_empty_page_with_no_cursor(app, table):
    with session_scope(app) as session:
        rows, cursor = paging.paginate(session, select(things), [things.c.id], PageParams())

    assert (rows, cursor) == ([], None)


def test_rows_that_tie_on_the_sort_column_are_neither_skipped_nor_repeated(app, table):
    fill(app, ["same"] * 7 + ["other"] * 4)

    with session_scope(app) as session:
        seen, cursor = [], None
        while True:
            rows, cursor = paging.paginate(
                session, select(things), [things.c.name, things.c.id], PageParams(limit=3, cursor=cursor)
            )
            seen += [row.id for row in rows]
            if cursor is None:
                break

    assert sorted(seen) == list(range(1, 12))
    assert len(seen) == len(set(seen)) == 11
    assert seen == [8, 9, 10, 11, 1, 2, 3, 4, 5, 6, 7]  # "other" sorts before "same"; ids break the tie


def test_a_row_added_before_the_cursor_does_not_repeat_or_shift_the_next_page(app, table):
    fill(app, [f"thing {i}" for i in range(1, 9)], start_id=10)
    with session_scope(app) as session:
        first, cursor = paging.paginate(session, select(things), [things.c.id], PageParams(limit=4))
    fill(app, ["newcomer"], start_id=1)

    with session_scope(app) as session:
        second, _ = paging.paginate(session, select(things), [things.c.id], PageParams(limit=4, cursor=cursor))

    assert [row.id for row in first] == [10, 11, 12, 13]
    assert [row.id for row in second] == [14, 15, 16, 17]


def test_a_sort_on_a_date_pages_the_same_way(app, table):
    fill(app, [f"thing {i}" for i in range(9)])

    with session_scope(app) as session:
        seen, cursor = [], None
        while True:
            rows, cursor = paging.paginate(
                session, select(things), [things.c.added, things.c.id], PageParams(limit=4, cursor=cursor)
            )
            seen += [row.id for row in rows]
            if cursor is None:
                break

    assert seen == list(range(1, 10))


# --- newest first -------------------------------------------------------------------------------------------------


def test_walking_newest_first_gives_every_row_once_in_reverse_order(app, table):
    names = [f"thing {i:03}" for i in range(11)]
    fill(app, names)

    pages = walk(app, None, [things.c.added, things.c.id], limit=4, descending=True)

    assert [len(page) for page in pages] == [4, 4, 3]
    assert [name for page in pages for name in page] == list(reversed(names))


def test_walking_newest_first_over_rows_that_share_a_moment_neither_skips_nor_repeats(app, table):
    with session_scope(app) as session:
        session.execute(insert(things), [{"id": i, "name": f"t{i}", "added": EPOCH} for i in range(1, 9)])

    pages = walk(app, None, [things.c.added, things.c.id], limit=3, descending=True)

    assert [name for page in pages for name in page] == [f"t{i}" for i in range(8, 0, -1)]


def test_a_row_added_after_the_cursor_does_not_disturb_the_older_pages_newest_first(app, table):
    fill(app, [f"thing {i}" for i in range(8)])
    with session_scope(app) as session:
        first, cursor = paging.paginate(session, select(things), [things.c.added, things.c.id],
                                        PageParams(limit=3), descending=True)
    fill(app, ["newcomer"], start_id=100)

    with session_scope(app) as session:
        second, _ = paging.paginate(session, select(things), [things.c.added, things.c.id],
                                    PageParams(limit=3, cursor=cursor), descending=True)

    assert [row.id for row in first] == [8, 7, 6]
    assert [row.id for row in second] == [5, 4, 3]


# --- the cursor ---------------------------------------------------------------------------------------------------


def test_a_cursor_is_opaque_text_that_round_trips_its_key():
    cursor = paging.encode_cursor([3, "Ada", EPOCH, None])

    assert isinstance(cursor, str) and "=" not in cursor
    assert paging.decode_cursor(cursor, 4) == [3, "Ada", EPOCH, None]


@pytest.mark.parametrize("cursor", ["", "garbage", "not base64 !!", "e30", "eyJ2IjoyLCJhZnRlciI6WzFdfQ", "bnVsbA"])
def test_a_cursor_the_api_did_not_issue_is_refused_as_a_bad_request(cursor):
    with pytest.raises(InvalidRequest) as refused:
        paging.decode_cursor(cursor, 1)

    assert refused.value.errors[0]["loc"] == ["cursor"]


def test_a_cursor_for_a_list_sorted_another_way_is_refused():
    cursor = paging.encode_cursor([1, 2])

    with pytest.raises(InvalidRequest):
        paging.decode_cursor(cursor, 1)


def test_a_cursor_holds_only_what_json_can(app):
    with pytest.raises(TypeError, match="cannot put a object"):
        paging.encode_cursor([object()])
