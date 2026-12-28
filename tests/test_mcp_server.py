# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""The MCP server (slice 14, spec 4.16, ADR 0009): the API's keys and nothing else, the same switch, scope and rate
limit, a small set of task-shaped tools that are thin calls to what the API answers with, History that says "through
key ... mcp", and nothing offered that an agent must not do unattended."""
from __future__ import annotations

import json

import pytest
from libraryassembler import asgi
from libraryassembler.database import get_session_factory
from libraryassembler.mcp_server import build
from libraryassembler.mcp_server import tools as mcp_tools
from libraryassembler.mcp_server.auth import Window
from libraryassembler.provenance import Activity
from libraryassembler.settings import service as settings
from sqlalchemy import select
from starlette.testclient import TestClient

from test_api_keys import house, make_key
from test_placement import ADMIN

HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def mcp(house, csrf_token):
    app, ids, browsers = house
    read = make_key(browsers["Sam"], csrf_token, label="reader", scope="read_only")
    write = make_key(browsers["Sam"], csrf_token, label="agent-laptop", scope="read_write")
    admin = make_key(browsers["Ana"], csrf_token, label="ana-agent", scope="read_write")
    with TestClient(asgi.compose(app, mcp=build(app))) as client:
        yield client, {"read": read, "write": write, "admin": admin}, app


def rpc(client, key, method, params=None, ident=1):
    headers = dict(HEADERS)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": ident, "method": method,
                                                      "params": params or {}})


def call(client, key, tool, **arguments):
    response = rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def text_of(result) -> str:
    return " ".join(block["text"] for block in result["content"] if block["type"] == "text")


def data_of(result):
    return result.get("structuredContent") or json.loads(text_of(result))


# --- who may call --------------------------------------------------------------------------------------------------


def test_a_call_with_no_key_a_wrong_key_or_a_key_in_the_address_is_refused_as_the_api_refuses(mcp):
    client, keys, app = mcp
    none = rpc(client, None, "tools/list")
    assert none.status_code == 401 and none.headers["www-authenticate"] == "Bearer"
    assert none.json()["reason"] == "api_key_missing" and none.headers["content-type"].startswith("application/problem")
    wrong = rpc(client, "la_abcdefgh_" + "A" * 43, "tools/list")
    assert wrong.status_code == 401 and wrong.json()["reason"] == "api_key_invalid"
    assert client.post("/mcp?key=" + keys["read"], headers=HEADERS, json={}).status_code == 401


def test_the_api_switch_turns_the_mcp_server_off_before_the_key_is_looked_at(mcp):
    client, keys, app = mcp
    with app.app_context():
        session = get_session_factory(app)()
        settings.change(session, ADMIN, {"api_enabled": False})
        session.commit()
        session.close()
    for key in (keys["read"], "la_abcdefgh_" + "A" * 43, None):
        refused = rpc(client, key, "tools/list")
        assert refused.status_code == 503 and refused.json()["reason"] == "api_switched_off"


def test_a_key_is_rate_limited_per_key_with_retry_after():
    window = Window()
    assert [window.hit("k", 3, now=float(n)) for n in range(3)] == [None, None, None]
    wait = window.hit("k", 3, now=3.0)
    assert wait is not None and 1 <= wait <= 61
    assert window.hit("other", 3, now=3.0) is None
    assert window.hit("k", 3, now=61.0) is None  # the first call has left the minute


# --- what is offered -----------------------------------------------------------------------------------------------


def test_the_tools_are_the_small_task_shaped_set_and_none_is_destructive_or_an_admin_action(mcp):
    client, keys, app = mcp
    listed = rpc(client, keys["read"], "tools/list").json()["result"]["tools"]
    names = {tool["name"] for tool in listed}
    assert names == set(mcp_tools.READ_TOOLS) | set(mcp_tools.WRITE_TOOLS)
    assert not [name for name in names for word in mcp_tools.LEFT_OUT if word in name]
    for tool in listed:
        assert tool["annotations"]["destructiveHint"] is False
        assert tool["annotations"]["readOnlyHint"] is (tool["name"] in mcp_tools.READ_TOOLS)
    assert "force" not in json.dumps([tool["inputSchema"] for tool in listed if tool["name"] == "pick_release"])
    resources = rpc(client, keys["read"], "resources/list").json()["result"]["resources"]
    assert {item["uri"] for item in resources} == set(mcp_tools.RESOURCES)


def test_nothing_the_api_does_to_replace_remove_merge_undo_or_change_settings_has_a_tool(mcp):
    client, keys, app = mcp
    names = {tool["name"] for tool in rpc(client, keys["read"], "tools/list").json()["result"]["tools"]}
    for forbidden in ("delete_copy", "restore_copy", "merge_media", "undo_arrival", "undo_copy", "undo_merge",
                      "update_setting", "add_indexer", "add_client", "reset_password", "create_key",
                      "replace_copy", "adopt_library", "run_truth_discovery", "upload_arrival"):
        assert forbidden not in names
    answer = rpc(client, keys["admin"], "tools/call", {"name": "merge_media", "arguments": {}})
    assert answer.status_code == 200 and (answer.json().get("error") or answer.json()["result"]["isError"])


# --- reading and acting --------------------------------------------------------------------------------------------


def test_a_read_only_key_reads_and_is_refused_a_change_with_the_apis_reason(mcp):
    client, keys, app = mcp
    found = call(client, keys["read"], "search_library", query="")
    assert found["isError"] is False and data_of(found)["total"] == 0
    refused = call(client, keys["read"], "request_title", title="Dune", formats=["book"])
    assert refused["isError"] is True and "api_scope_too_small" in text_of(refused)
    assert call(client, keys["read"], "get_health")["isError"] is False
    assert call(client, keys["read"], "list_review")["isError"] is False


def test_a_read_write_key_asks_for_a_title_and_it_is_wanted_and_history_says_through_key_mcp(mcp):
    client, keys, app = mcp
    made = call(client, keys["write"], "request_title", title="Dune", authors=["Frank Herbert"],
                formats=["book", "audiobook"], work="openlibrary:OL893415W")
    assert made["isError"] is False, text_of(made)
    answer = data_of(made)
    assert [one["result"] for one in answer["results"]] == ["made", "made"]
    media_id = answer["media"]["id"]
    found = data_of(call(client, keys["write"], "get_media", media_id=media_id))
    assert found["title"] == "Dune" and found["history"], found
    assert any(item["through"] == "mcp" and "agent-laptop" in item["by"] for item in found["history"])
    wanted = data_of(call(client, keys["read"], "list_wanted"))
    assert media_id in {item["media"]["id"] for item in wanted["items"]}
    again = data_of(call(client, keys["write"], "request_title", title="Dune", formats=["book"],
                         work="openlibrary:OL893415W"))
    assert again["result"] == "already wanted"
    searched = data_of(call(client, keys["read"], "search_library", query="dune"))
    assert searched["total"] == 1 and searched["items"][0]["wanted"] is True
    with app.app_context():
        session = get_session_factory(app)()
        try:
            assert session.scalars(select(Activity.through).where(Activity.through == "mcp")).first() == "mcp"
        finally:
            session.close()


def test_a_refusal_comes_back_as_a_tool_error_with_its_reason_code(mcp):
    client, keys, app = mcp
    missing = call(client, keys["read"], "get_media", media_id=999)
    assert missing["isError"] is True and "media_not_found" in text_of(missing)
    bad = call(client, keys["write"], "pick_release", media_id=999, release_id=1)
    assert bad["isError"] is True


def test_the_resources_read_the_summary_and_the_health(mcp):
    client, keys, app = mcp
    summary = rpc(client, keys["read"], "resources/read", {"uri": "library://summary"}).json()["result"]
    assert json.loads(summary["contents"][0]["text"])["counts"] == {"book": 0, "audiobook": 0}
    health = rpc(client, keys["read"], "resources/read", {"uri": "library://health"}).json()["result"]
    assert "problems" in json.loads(health["contents"][0]["text"])


def test_without_the_mcp_app_the_path_is_reserved_and_answers_501(house):
    app, ids, browsers = house
    assert TestClient(asgi.compose(app)).get("/mcp").status_code == 501


# --- the page for agents -------------------------------------------------------------------------------------------


def test_the_for_agents_page_is_built_from_the_api_document_and_the_tool_list(mcp):
    from pathlib import Path

    from libraryassembler.mcp_server import docs

    client, keys, app = mcp
    document = app.test_client().get("/api/v1/openapi.json").get_json()
    page = docs.render(document, docs.tool_list(app))
    stored = (Path(__file__).resolve().parents[1] / "docs" / "for-agents.md").read_text(encoding="utf-8")
    assert stored == page, "docs/for-agents.md is out of step: run  python -m libraryassembler.mcp_server.docs > docs/for-agents.md"
    for name in (*mcp_tools.READ_TOOLS, *mcp_tools.WRITE_TOOLS):
        assert f"#### `{name}`" in page
    assert "/api/v1/media" in page and "What an agent is never offered" in page


def test_an_agent_can_read_a_review_item_and_resolve_it_but_a_read_only_key_cannot(mcp):
    from libraryassembler.ingestion import review as review_service

    client, keys, app = mcp
    assert call(client, keys["read"], "list_review")["isError"] is False
    missing = call(client, keys["read"], "get_review_item", item_id=999)
    assert missing["isError"] is True and "review_item_not_found" in text_of(missing)
    refused = call(client, keys["read"], "resolve_review_item", item_id=1, action="leave")
    assert refused["isError"] is True and "api_scope_too_small" in text_of(refused)
    nothing = call(client, keys["write"], "resolve_review_item", item_id=999, action="leave")
    assert nothing["isError"] is True and "review_item_not_found" in text_of(nothing)
    odd = call(client, keys["write"], "resolve_review_item", item_id=999, action="shred")
    assert odd["isError"] is True
    assert review_service.MAX_CANDIDATES == 3  # the tool describes up to three, none preselected
