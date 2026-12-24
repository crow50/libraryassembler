"""The household switch that turns the API off (#92, spec 4.15, ADR 0009).

The ticket's tests: with the switch off, a valid key's call is refused with the reason; switching it back on restores
access. Around them: who may switch it, that it is recorded, what stays open, and that nothing is counted while off.
"""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.database import session_scope
from libraryassembler.members import throttle
from libraryassembler.provenance import Entity, history
from libraryassembler.provenance.vocabulary import ActivityKind
from libraryassembler.settings import REGISTRY, service
from sqlalchemy import select

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


@pytest.fixture
def house(ready_app, add_member, sign_in):
    """Ana (admin) and Sam (member), each signed in, and a throwaway route for programs."""
    app = ready_app

    @app.get("/api/v1/_probe")
    def probe():
        return {"reached": True}

    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return app, browsers


def make_key(browser, csrf_token, label="agent-laptop") -> str:
    token = csrf_token(browser, "/account")
    browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": "read_only", "expiry": "never"})
    return KEY_SHAPE.search(browser.get("/account").get_data(as_text=True)).group(0)


def call(app, key, path="/api/v1/me", **environ):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return app.test_client().get(path, headers=headers, environ_overrides=environ)


def switch(browser, csrf_token, on: bool):
    data = {"csrf_token": csrf_token(browser, "/settings/system")}
    if on:
        data["api_enabled"] = "on"
    return browser.post("/settings/system", data=data)


def test_the_api_is_on_by_default_and_the_setting_is_in_section_6s_list(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)

    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "api_enabled") is True
    assert REGISTRY["api_enabled"].group == "system" and REGISTRY["api_enabled"].default is True
    assert call(app, key).status_code == 200


def test_the_system_page_has_the_switch_ticked_until_an_admin_unticks_it(house, csrf_token):
    app, browsers = house

    assert '<input type="checkbox" name="api_enabled" checked>' in browsers["Ana"].get(
        "/settings/system").get_data(as_text=True)
    switch(browsers["Ana"], csrf_token, on=False)

    assert '<input type="checkbox" name="api_enabled">' in browsers["Ana"].get(
        "/settings/system").get_data(as_text=True)


def test_with_the_switch_off_a_valid_keys_call_is_refused_with_the_reason(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    assert call(app, key).status_code == 200

    response = switch(browsers["Ana"], csrf_token, on=False)
    refused = call(app, key)

    assert response.status_code == 303
    assert refused.status_code == 503 and refused.mimetype == "application/problem+json"
    body = refused.get_json()
    assert body["reason"] == "api_switched_off" and body["detail"] == "An admin has switched the API off."
    assert body["type"] == "urn:libraryassembler:reason:api_switched_off" and body["details"] == {}


def test_switching_it_back_on_restores_access_with_the_same_key(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    switch(browsers["Ana"], csrf_token, on=False)
    assert call(app, key).status_code == 503

    switch(browsers["Ana"], csrf_token, on=True)

    assert call(app, key).status_code == 200 and call(app, key).get_json()["member"]["name"] == "Sam"


def test_every_call_that_needs_a_key_gets_the_same_answer_whatever_the_key(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    browsers["Sam"].post(f"/account/keys/{1}/revoke", data={"csrf_token": csrf_token(browsers["Sam"], "/account")})
    switch(browsers["Ana"], csrf_token, on=False)

    for sent in (key, "la_AbCd1234_" + "x" * 43, "nonsense", None):
        assert call(app, sent).get_json()["reason"] == "api_switched_off", sent
        assert call(app, sent, "/api/v1/_probe").status_code == 503


def test_nothing_is_counted_against_an_address_while_the_api_is_off(house, csrf_token):
    app, browsers = house
    switch(browsers["Ana"], csrf_token, on=False)

    for _ in range(8):
        call(app, "la_AbCd1234_" + "x" * 43, REMOTE_ADDR="203.0.113.9")

    with app.app_context(), session_scope(app) as session:
        assert throttle.wait(session, (throttle.API_ADDRESS, "203.0.113.9")) == 0
    switch(browsers["Ana"], csrf_token, on=True)
    assert call(app, "la_AbCd1234_" + "x" * 43, REMOTE_ADDR="203.0.113.9").get_json()["reason"] == "api_key_invalid"


def test_the_health_check_and_the_api_document_keep_answering(house, csrf_token):
    app, browsers = house
    switch(browsers["Ana"], csrf_token, on=False)

    assert call(app, None, "/api/v1/health").status_code == 200
    assert call(app, None, "/api/v1/openapi.json").status_code == 200


def test_the_pages_are_not_affected_and_keys_can_still_be_made_and_revoked(house, csrf_token):
    app, browsers = house
    switch(browsers["Ana"], csrf_token, on=False)

    assert browsers["Sam"].get("/").status_code == 200
    key = make_key(browsers["Sam"], csrf_token)
    page = html.unescape(browsers["Sam"].get("/account").get_data(as_text=True))
    assert key not in page and "An admin has switched the API off." in page
    assert call(app, key).status_code == 503


def test_the_account_page_says_nothing_about_it_while_it_is_on(house, csrf_token):
    app, browsers = house

    assert "switched the API off" not in browsers["Sam"].get("/account").get_data(as_text=True)


def test_the_change_is_recorded_in_history_with_old_and_new(house, csrf_token):
    app, browsers = house
    switch(browsers["Ana"], csrf_token, on=False)
    switch(browsers["Ana"], csrf_token, on=True)

    with app.app_context(), session_scope(app) as session:
        items = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items
        changes = [entity.attributes for entity in session.scalars(
            select(Entity).where(Entity.kind == "setting").order_by(Entity.id))]

    assert [(item.by, item.through) for item in items] == [("Ana", "web")] * 2
    assert changes == [{"setting": "api_enabled", "old": True, "new": False},
                       {"setting": "api_enabled", "old": False, "new": True}]


def test_switching_it_to_what_it_already_is_changes_and_records_nothing(house, csrf_token):
    app, browsers = house

    switch(browsers["Ana"], csrf_token, on=True)

    with app.app_context(), session_scope(app) as session:
        assert history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items == []


def test_a_plain_member_cannot_switch_it_off(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)

    response = browsers["Sam"].post("/settings/system", data={
        "csrf_token": csrf_token(browsers["Sam"], "/account")})

    assert response.status_code == 403 and call(app, key).status_code == 200


def test_the_switch_is_not_reachable_through_the_api(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)

    assert not [path for path in call(app, None, "/api/v1/openapi.json").get_json()["paths"] if "setting" in path]
    assert call(app, key, "/api/v1/settings").status_code == 404


def test_a_restart_keeps_the_switch(house, csrf_token):
    app, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    switch(browsers["Ana"], csrf_token, on=False)

    from libraryassembler import create_app

    restarted = create_app(app.config["APP_CONFIG"])

    assert call(restarted, key).status_code == 503, "it is in the database, so it survives a restart"
