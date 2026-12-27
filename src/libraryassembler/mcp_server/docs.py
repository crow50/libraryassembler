"""The "For agents" page, built from the OpenAPI document and the MCP tool list so it cannot drift from either (spec
4.16, ADR 0009).

``docs/for-agents.md`` is this module's output; ``tests/test_mcp_server.py`` fails when it is not, and says how to
regenerate it: ``python -m libraryassembler.mcp_server.docs > docs/for-agents.md``.
"""
# flake8: noqa: E501  (the page is prose; a line of it is as long as the sentence)
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from ..api.limits import DEFAULT_LIMIT
from .tools import LEFT_OUT, RESOURCES, WRITE_TOOLS

_METHODS = ("get", "post", "put", "patch", "delete")


def tool_list(flask_app) -> list[dict[str, Any]]:
    """The tools the MCP server offers: name, description, whether it changes anything, and its arguments."""
    from mcp.server.mcpserver import MCPServer

    from .tools import register

    server = MCPServer(name="LibraryAssembler")
    register(server, flask_app)
    found = asyncio.run(server.list_tools())
    out = []
    for tool in sorted(found, key=lambda item: item.name):
        schema = tool.input_schema if hasattr(tool, "input_schema") else tool.inputSchema
        out.append({"name": tool.name, "description": tool.description, "changes": tool.name in WRITE_TOOLS,
                    "arguments": [{"name": name, "type": _type(spec), "required": name in schema.get("required", [])}
                                  for name, spec in schema.get("properties", {}).items()]})
    return out


def _type(spec: dict[str, Any]) -> str:
    if "type" in spec:
        return spec["type"] if spec["type"] != "array" else f"list of {spec.get('items', {}).get('type', 'values')}"
    options = [item.get("type", "value") for item in spec.get("anyOf", []) if item.get("type") != "null"]
    return " or ".join(options) or "value"


def render(document: dict[str, Any], tools: list[dict[str, Any]]) -> str:
    """The page, as Markdown."""
    lines = [
        "# LibraryAssembler for agents",
        "",
        "<!-- Generated: python -m libraryassembler.mcp_server.docs > docs/for-agents.md. Do not edit by hand. -->",
        "",
        "A program or an AI agent can use the library two ways, with the same keys: a JSON API under `/api/v1` and an MCP "
        "server at `/mcp`. Both are thin fronts over the same code the pages use, so they say the same things and refuse "
        "for the same reasons ([ADR 0009](adr/0009-api-mcp-and-agent-integration.md)). The household's other fronts "
        "(the pages, the command line) are not described here.",
        "",
        "## Keys and scopes",
        "",
        "- A member makes a key on their account page: a label (what History calls the agent), a scope and an expiry. "
        "The key is shown once, as `la_<8 characters>_<43 characters>`; keep it like a password. An admin can revoke "
        "any key; a key stops working when its member is removed or an admin resets their password.",
        "- Send it as `Authorization: Bearer la_...` and nothing else. A cookie, a key in the address and the proxy header "
        "are never credentials.",
        "- **Read-only** keys can read and search. **Read-write** keys can also ask for titles, run an interactive search, "
        "pick a release and answer suggestions. Give an agent the smallest scope that does its job.",
        "- A key acts as its member, with their role as it is now. History reads \"by Sam, through key agent-laptop\", and "
        "says `api` or `mcp` for how it was made.",
        "- An admin can switch the whole API and MCP server off (Settings > System): every call is then refused with "
        f"`api_switched_off` (503). A key is limited to {DEFAULT_LIMIT} calls a minute (`api_rate_limited`, 429, with `Retry-After`).",
        "- A refusal is an RFC 9457 problem document with a `reason` code from a closed list "
        "([reasons.md](reasons.md)). Over MCP the same code and sentence come back as a tool error "
        "(`code: sentence`).",
        "",
        "## What an agent is never offered",
        "",
        "Replacing or removing a copy, merging, undoing, adopting an existing library, and changing settings or "
        "connections are not tools. An agent acts without a person reading each step, so these stay in the pages (and, "
        "for undo, the API for a person's own program). An agent also cannot force a release the library rejected.",
        "",
        "## The MCP server",
        "",
        "Streamable HTTP at `/mcp` under the library's base address, one JSON answer per request, no session kept. "
        "Point an MCP client at it with the key in an `Authorization` header. Tools that only read are marked read-only.",
        "",
        "### Tools",
        "",
    ]
    for tool in tools:
        kind = "changes the library (read-write key)" if tool["changes"] else "read-only"
        arguments = ", ".join(f"`{item['name']}`{'' if item['required'] else '?'} ({item['type']})"
                              for item in tool["arguments"]) or "none"
        lines += [f"#### `{tool['name']}`", "", f"{tool['description']}", "", f"- {kind}", f"- arguments: {arguments}", ""]
    lines += ["### Resources", "", *[f"- `{uri}`" for uri in RESOURCES], "",
              "There are no prompts.", "",
              f"The tool names hold none of these words, and a test keeps it so: {', '.join(LEFT_OUT)}.", "",
              "## The JSON API", "",
              f"{document.get('info', {}).get('description', '').strip()}".strip(), "",
              "The full document is served, without a key, at `/api/v1/openapi.json`. Its operations:", "",
              "| Method | Path | What it does |", "|---|---|---|"]
    rows = []
    for path, item in sorted(document.get("paths", {}).items()):
        for method in _METHODS:
            if method in item:
                summary = (item[method].get("description") or item[method].get("summary") or "").strip()
                summary = " ".join(summary.split())
                first = summary.split(". ")[0].rstrip(".") + "." if summary else ""
                rows.append(f"| {method.upper()} | `{path}` | {first.replace('|', '/')} |")
    lines += rows + [""]
    lines += ["See [api.md](api.md) for the decided values (paging, limits, errors).", ""]
    return "\n".join(lines)


def _temporary_app():  # pragma: no cover - used by the command that writes the page
    from .. import create_app
    from ..config import AppConfig
    from ..database import get_engine, init_db

    home = tempfile.mkdtemp(prefix="la-agents-doc-")
    app = create_app(AppConfig(database_url=f"sqlite:///{Path(home) / 'x.db'}", testing=True, sql_echo=False,
                               secret_key="docs"))
    with app.app_context():
        init_db()
    return app, get_engine


if __name__ == "__main__":  # pragma: no cover
    flask_app, engine_of = _temporary_app()
    document = flask_app.test_client().get("/api/v1/openapi.json").get_json()
    print(render(document, tool_list(flask_app)), end="")
    engine_of(flask_app).dispose()
