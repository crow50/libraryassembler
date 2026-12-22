"""The /api/v1 front: a versioned JSON API over the same service layer as the pages (ADR 0009).

Routes live in ``routes/api_v1.py`` and hold no logic: they parse the request, call a service function and
render the answer. What is shared by every route sits here: the OpenAPI document (``spec``), refusals as
problem details (``problems``), the models (``schemas``) and paging (``paging``).
"""
from __future__ import annotations

from flask import Flask

from . import problems
from .spec import PREFIX, reset, spec


def init_app(app: Flask) -> None:
    """Teach the application to answer an API call, or a mistake in one, as problem details."""
    reset()
    problems.init_app(app)


__all__ = ["PREFIX", "init_app", "spec"]
