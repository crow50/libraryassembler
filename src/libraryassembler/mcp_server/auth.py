"""Who is calling the MCP endpoint: the API's keys and nothing else (docs/api.md, ADR 0009).

An ASGI layer in front of the MCP handler does what the API's request hook does: the household switch first (nothing
is tried or counted while the API is off), then the key (a wrong, revoked or expired one counts against the client's
address), then the per-key rate limit. A refusal is an RFC 9457 problem document with its reason, as in the API. What
passes becomes a ``Caller``, available to the tools for the rest of that request: the member as they are now, the key
(its label is recorded as the software agent, never the key) and its scope.

The session cookie, the proxy header and a key in the query string are never credentials here either.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock

import anyio
from flask import Flask
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ..api import switch
from ..api.limits import DEFAULT_LIMIT, WINDOW
from ..database import get_session_factory
from ..members import keys, proxies
from ..members.service import Acting
from ..provenance.vocabulary import Through
from ..refusal import STATUS_FOR_REASON, Refusal


@dataclass(frozen=True, slots=True)
class Caller:
    """Who the tools act as, for one request."""

    acting: Acting
    scope: keys.Scope
    key_id: str

    def may_change(self) -> bool:
        return self.scope is keys.Scope.READ_WRITE


CALLER: ContextVar[Caller | None] = ContextVar("mcp_caller", default=None)


class Window:
    """At most ``limit`` calls a minute for each key, counted in memory (one process, ADR 0004)."""

    def __init__(self) -> None:
        self._seen: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def hit(self, key_id: str, limit: int, now: float | None = None) -> int | None:
        """Count a call. ``None`` when allowed, else the seconds to wait."""
        clock = time.monotonic() if now is None else now
        with self._lock:
            calls = self._seen[key_id]
            while calls and clock - calls[0] >= WINDOW:
                calls.popleft()
            if len(calls) >= limit:
                return max(1, int(WINDOW - (clock - calls[0])) + 1)
            calls.append(clock)
            return None


def _problem(refusal: Refusal, wait: int | None = None) -> tuple[int, dict[str, str], bytes]:
    status = STATUS_FOR_REASON.get(refusal.code, 400)
    body = {"type": f"urn:libraryassembler:reason:{refusal.code}", "title": "Refused", "status": status,
            "detail": refusal.detail, "reason": refusal.code, "details": dict(refusal.details or {})}
    headers = {"content-type": "application/problem+json"}
    if status == 401:
        headers["www-authenticate"] = "Bearer"
    if wait is not None:
        headers["retry-after"] = str(wait)
    return status, headers, (json.dumps(body, default=str, separators=(",", ":")) + "\n").encode()


def check(flask_app: Flask, window: Window, authorization: str | None, remote: str, forwarded: str | None) -> Caller:
    """Authenticate one call, or raise the refusal that says why not. Runs in a thread: it uses the database."""
    factory = get_session_factory(flask_app)
    session = factory()
    try:
        with flask_app.app_context():
            if not switch.enabled(session):
                raise Refusal("api_switched_off")  # before the key: nothing is tried, nothing is counted
            address = proxies.client_address(remote, forwarded, flask_app.config["TRUSTED_PROXIES"])
            try:
                found = keys.authenticate(session, authorization, address)
            except Refusal:
                session.commit()  # a failed key is counted against the address, which is the point of keeping it
                raise
            session.commit()
            limit = int(flask_app.config.get("API_RATE_LIMIT", DEFAULT_LIMIT))
            wait = window.hit(found.key_id, limit)
            if wait is not None:
                raise Refusal("api_rate_limited", {"limit": limit, "window": WINDOW, "retry_after": wait})
            return Caller(Acting.of(found.member, through=Through.MCP, key=found.recorded_key), found.scope,
                          found.key_id)
    finally:
        session.close()


class RequireKey:
    """Wrap an ASGI app so only a call with a good key reaches it, and the tools can ask who is calling."""

    def __init__(self, app: ASGIApp, flask_app: Flask) -> None:
        self.app, self.flask_app, self.window = app, flask_app, Window()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        remote = (scope.get("client") or ("", 0))[0] or ""
        try:
            caller = await anyio.to_thread.run_sync(
                check, self.flask_app, self.window, headers.get("authorization"), remote,
                headers.get("x-forwarded-for"))
        except Refusal as refusal:
            slowed = refusal.code in ("api_rate_limited", "attempts_slowed")
            wait = (refusal.details or {}).get("retry_after") if slowed else None
            status, answer_headers, body = _problem(refusal, wait)
            await send({"type": "http.response.start", "status": status,
                        "headers": [(k.encode(), v.encode()) for k, v in answer_headers.items()]})
            await send({"type": "http.response.body", "body": body})
            return
        token = CALLER.set(caller)
        try:
            await self.app(scope, receive, send)
        finally:
            CALLER.reset(token)


__all__ = ["CALLER", "Caller", "RequireKey", "Window", "check"]
