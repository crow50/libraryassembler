"""The MCP server (slice 14, spec 4.16, ADR 0009): a third thin front over the same service layer.

It runs in the server's own process at ``/mcp`` (streamable HTTP, one JSON answer per request, no session), asks for
the same API keys as ``/api/v1`` and is bound by the same switch, scope, role and rate limit (``auth.py``). Its tools
are a small set shaped around tasks (``tools.py``), each a call to the functions the API's answers are built by, so
the two cannot say different things. What an agent must not do unattended (replace, remove a copy, merge, undo,
adoption, settings and connections) is not offered.
"""
from __future__ import annotations

from .server import build

__all__ = ["build"]
