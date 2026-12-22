"""The rate limit of the API: per key, 120 requests a minute (docs/api.md), with Flask-Limiter.

The counts are in memory: the library is one process (ADR 0004), and a limit of a minute has nothing worth keeping
across a restart. Going over is refused with ``api_rate_limited`` and a ``Retry-After``. Only a call made with a key is
counted here; a wrong key is the business of ``members/throttle.py`` and the open routes are not limited at all.
"""
from __future__ import annotations

import math
import time

from flask import Blueprint, Flask, current_app, g
from flask_limiter import Limiter, RateLimitExceeded

from ..refusal import Refusal
from .problems import ApiRefusal

#: Requests a key may make in WINDOW seconds. ``app.config["API_RATE_LIMIT"]`` can set another number, for a test.
DEFAULT_LIMIT = 120
WINDOW = 60


def _limit() -> str:
    return f"{current_app.config.get('API_RATE_LIMIT', DEFAULT_LIMIT)} per {WINDOW} second"


def _key() -> str:
    return g.api_key.key_id


def _no_key() -> bool:
    return g.get("api_key") is None


def init_app(app: Flask, api: Blueprint) -> Limiter:
    """Limit the API blueprint by key. Called after the request hook that authenticates, so a key is known by then."""
    limiter = Limiter(key_func=_key, app=app, storage_uri="memory://", default_limits=[],
                      headers_enabled=False)
    limiter.limit(_limit, key_func=_key, exempt_when=_no_key)(api)

    @app.errorhandler(RateLimitExceeded)
    def over_the_limit(error: RateLimitExceeded):
        current = limiter.current_limit
        retry_after = min(WINDOW, max(1, math.ceil(current.reset_at - time.time()))) if current else WINDOW
        raise_for = Refusal("api_rate_limited", {"limit": current_app.config.get("API_RATE_LIMIT", DEFAULT_LIMIT),
                                                 "window": WINDOW, "retry_after": retry_after})
        return app.handle_user_exception(ApiRefusal(raise_for.code, raise_for.details))

    return limiter


__all__ = ["DEFAULT_LIMIT", "WINDOW", "init_app"]
