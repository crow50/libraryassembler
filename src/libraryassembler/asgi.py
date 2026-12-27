"""One process, one port: a small Starlette front over the Flask app.

``docs/api.md`` decided the serving: uvicorn runs one Starlette application, which mounts Flask at ``/`` through
``a2wsgi`` and serves the MCP server (``mcp_server/``) at ``/mcp``, where it asks for the API's keys. The household's
base URL may carry a sub-path (ADR 0006); it prefixes every route, so Flask sees it as its script root and builds links
with it.
"""
from __future__ import annotations

import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from a2wsgi import WSGIMiddleware
from flask import Flask
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.types import ASGIApp

from .config import AppConfig
from .provenance.vocabulary import Through

_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
_ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def base_path(base_url: str) -> str:
    """Return the sub-path every route lives under: ``""`` for none, else ``"/library"`` and so on.

    ``base_url`` is a full ``http(s)`` URL or just an absolute path. Anything else is refused with a message that
    names the problem, because the library refuses to start on a bad setting (ADR 0006).
    """
    raw = base_url.strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if parts.query or parts.fragment or "?" in raw or "#" in raw:
        raise ValueError(f"base_url {base_url!r} must not have a query or a fragment")
    if raw.startswith("/") and not raw.startswith("//"):
        path = raw
    elif parts.scheme in ("http", "https") and parts.netloc:
        path = parts.path
    else:
        raise ValueError(
            f"base_url {base_url!r} must be an http or https URL such as https://home.example/library, "
            "or an absolute path such as /library"
        )
    segments = [segment for segment in path.split("/") if segment]
    for segment in segments:
        if segment in (".", "..") or not _SEGMENT.fullmatch(segment):
            raise ValueError(f"base_url {base_url!r} has a sub-path segment {segment!r} that is not allowed: "
                             "use letters, digits and . _ ~ - only, no dot segments")
    return "".join(f"/{segment}" for segment in segments)


async def _mcp_not_built_yet(request: Request) -> Response:
    """Answer ``/mcp`` until slice 14 mounts the MCP server there; Flask never sees the path."""
    return JSONResponse(
        {
            "type": "about:blank",
            "title": "Not Implemented",
            "status": 501,
            "detail": "The MCP server is reserved at this path and is not part of this version yet.",
        },
        status_code=501,
        media_type="application/problem+json",
    )


def compose(flask_app: Flask, *, base_path: str = "", mcp: tuple[ASGIApp, Starlette] | None = None) -> Starlette:
    """Put ``flask_app`` behind the Starlette front, everything under ``base_path``.

    ``mcp`` is what ``mcp_server.build`` made: the app that answers ``/mcp`` behind the API's key check, and the SDK's
    own application, whose lifespan runs with this one. Without it ``/mcp`` is reserved and answers 501, so Flask
    never sees the path either way.
    """
    answer = mcp[0] if mcp else _mcp_not_built_yet
    mcp_route = Route("/mcp", answer, methods=_ALL_METHODS)
    routes = [
        mcp_route,
        Route("/mcp/{rest:path}", _mcp_not_built_yet, methods=_ALL_METHODS),
        Mount("/", app=WSGIMiddleware(flask_app)),
    ]
    if base_path:
        routes = [Mount(base_path, routes=routes)]
    lifespan = None
    if mcp:
        sdk_app = mcp[1]

        @asynccontextmanager
        async def lifespan(app: Starlette):  # noqa: F811 - the one that runs the MCP session manager
            async with sdk_app.router.lifespan_context(sdk_app):
                yield

    return Starlette(routes=routes, lifespan=lifespan)


def _recover(flask_app: Flask) -> None:
    """A server that is starting settles the moves a restart cut short (spec 4.9) and places what was waiting."""
    from sqlalchemy.exc import OperationalError

    from .database import session_scope
    from .ingestion import identify, recovery, recycle

    try:
        with flask_app.app_context(), session_scope(flask_app) as session:
            acting = identify.library_acting(Through.BACKGROUND)
            recovery.recover(session)
            recycle.recover(session, acting)
            recovery.organize_waiting(session, acting)
    except OperationalError:
        flask_app.logger.warning("Start-up recovery skipped: the database has no tables yet.")


def create_asgi_app(config: AppConfig | None = None, *, announce_setup: bool = False) -> Starlette:
    """Build the Flask app from ``config`` and compose it under the base URL's sub-path.

    A server that is starting passes ``announce_setup``: with no admin yet, it prints a setup code to the console
    (spec 4.1). Building an app for any other purpose prints nothing.
    """
    from . import create_app
    from .members import setup

    config = config or AppConfig.load()
    flask_app = create_app(config)
    if announce_setup:
        _recover(flask_app)
        if not flask_app.config.get("TESTING"):  # a test must not leave a thread polling a database that is gone
            from . import workers

            workers.start(flask_app)
        # 0.0.0.0 is "every interface", not an address to open: a container says so rather than print it.
        host = "<this machine's address>" if config.host in ("0.0.0.0", "::") else config.host
        shown = config.base_url.strip().rstrip("/") or f"http://{host}:{config.port}"
        setup.announce(flask_app, address=shown)
    from .mcp_server import build as build_mcp

    return compose(flask_app, base_path=base_path(config.base_url), mcp=build_mcp(flask_app))


__all__ = ["base_path", "compose", "create_asgi_app"]
