"""Paging for every list in the API: an opaque cursor over a stable sort (docs/api.md).

A page is 50 items by default and 200 at most (``PageParams``). The cursor is the sort key of the last item sent,
so the next page starts right after it (keyset paging): nothing is skipped or repeated when rows are added or
removed between requests, and a deep page costs no more than the first. Sort ascending on columns that end with a
unique one, such as the row id.
"""
from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Row, Select, tuple_
from sqlalchemy.orm import Session

from .problems import InvalidRequest
from .schemas import PageParams

_VERSION = 1


def encode_cursor(key: Sequence[Any]) -> str:
    """Turn the sort key of the last item into the opaque string a client passes back."""
    payload = {"v": _VERSION, "after": [_to_json(value) for value in key]}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(cursor: str, width: int) -> list[Any]:
    """The sort key a cursor stands for, or ``InvalidRequest`` if it is not one issued for ``width`` columns."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
        after = payload["after"]
        if payload["v"] != _VERSION or not isinstance(after, list) or len(after) != width:
            raise ValueError("not this list's cursor")
        return [_from_json(value) for value in after]
    except (ValueError, KeyError, TypeError, binascii.Error) as error:
        raise InvalidRequest([{"loc": ["cursor"], "msg": "The cursor is not valid for this list.", "type": "cursor"}],
                             "The cursor is not valid for this list.") from error


def _to_json(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"t": value.isoformat()}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError(f"cannot put a {type(value).__name__} in a cursor; sort on numbers, text or dates")


def _from_json(value: Any) -> Any:
    if isinstance(value, dict):
        return datetime.fromisoformat(value["t"])
    return value


def paginate(
    session: Session,
    statement: Select,
    order_by: Sequence[ColumnElement],
    params: PageParams,
    *,
    key: Callable[[Row], Sequence[Any]] | None = None,
    descending: bool = False,
) -> tuple[list[Row], str | None]:
    """Run ``statement`` for one page: the rows, and the cursor of the next page (``None`` on the last).

    ``order_by`` are columns, the last one unique, all ascending or, with ``descending``, all descending (newest
    first), and ``statement`` must select them. ``key`` reads a row's sort key when the rows are not plain column
    rows.
    """
    read_key = key or (lambda row: [row._mapping[column] for column in order_by])
    if params.cursor:
        after = decode_cursor(params.cursor, len(order_by))
        if len(order_by) > 1:
            marker = tuple_(*order_by) < tuple_(*after) if descending else tuple_(*order_by) > tuple_(*after)
        else:
            marker = order_by[0] < after[0] if descending else order_by[0] > after[0]
        statement = statement.where(marker)
    ordering = [column.desc() for column in order_by] if descending else list(order_by)
    rows = list(session.execute(statement.order_by(*ordering).limit(params.limit + 1)))
    if len(rows) <= params.limit:
        return rows, None
    page = rows[: params.limit]
    return page, encode_cursor(read_key(page[-1]))


__all__ = ["decode_cursor", "encode_cursor", "paginate"]
