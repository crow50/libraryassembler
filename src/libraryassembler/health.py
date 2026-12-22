"""Health: does the library answer, and does its database?

A service function (ADR 0009): the page, the API and later MCP call it, and none of them holds this logic. It takes
the session it works in, so it does not depend on which front called it.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class Health:
    status: str


def check(session: Session) -> Health:
    """Confirm the database answers; an error from it is the failure, and is not hidden."""
    session.execute(text("SELECT 1"))
    return Health(status="ok")


__all__ = ["Health", "check"]
