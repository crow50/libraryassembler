"""Build the MCP endpoint: the SDK's server, the tools, and the key check in front, ready to mount (spec 4.16)."""
from __future__ import annotations

from flask import Flask
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.types import ASGIApp

from .auth import RequireKey
from .tools import register

NAME = "LibraryAssembler"
INSTRUCTIONS = (
    "The household's library of ebooks and audiobooks. Search it, ask for a title (search_works, then "
    "request_title), see what is wanted and why something is stuck, run an interactive search and pick a release, "
    "and answer a follow's suggestions. A key that can only read may use the search and list tools. The library "
    "never replaces, removes, merges or undoes anything, and never changes its settings, through this server.")


def build(flask_app: Flask) -> tuple[ASGIApp, Starlette]:
    """The MCP server for ``flask_app``: the ASGI app that answers ``/mcp`` (behind the key check), and the SDK's own
    application, whose lifespan (its start-up and shut-down) the front application has to run."""
    server = MCPServer(name=NAME, instructions=INSTRUCTIONS)
    register(server, flask_app)
    # One JSON answer per request and no session kept: every call carries its own key, so nothing is remembered between
    # calls, and one process holds no state a restart would lose. The SDK's DNS-rebinding check is for a server with no
    # key; this one refuses every call without one.
    sdk_app = server.streamable_http_app(
        streamable_http_path="/mcp", json_response=True, stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    endpoint = next(route.endpoint for route in sdk_app.routes if getattr(route, "path", "") == "/mcp")
    guarded = RequireKey(endpoint, flask_app)
    return guarded, sdk_app


__all__ = ["INSTRUCTIONS", "NAME", "build"]
