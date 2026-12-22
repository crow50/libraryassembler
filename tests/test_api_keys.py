"""Per-member API keys and API authentication (#91, spec 4.15, ADR 0009, docs/api.md).

The ticket's tests for each rule, including a read-only key refused on a write, a revoked key refused, and History
reading "through key <label>". They go through the account page where a member makes a key, and through the real
``GET /api/v1/me`` and a throwaway write route, where a program uses one.
"""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.database import session_scope
from libraryassembler.members import Acting, Member, keys, service, throttle
from libraryassembler.members.keys import StoredKey
from libraryassembler.provenance import Agent, Entity, history, recording
from libraryassembler.provenance.vocabulary import ActivityKind
from libraryassembler.members import web
from sqlalchemy import select, text

PASSWORD = "correct horse battery staple"
KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")
T0 = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)


def at(**delta) -> datetime:
    return T0 + timedelta(**delta)


@pytest.fixture
def house(ready_app, add_member, sign_in):
    """Ana (admin) and Sam (member) with a browser each, and throwaway routes for programs to call."""
    app = ready_app

    @app.get("/api/v1/_probe")
    def probe_read():
        return {"member": web.acting().actor.responsible.name}

    @app.route("/api/v1/_probe", methods=["POST", "PUT", "PATCH", "DELETE"])
    def probe_write():
        from libraryassembler.database import get_session

        recording.record_settings_change(get_session(), web.acting().actor, through=web.acting().through,
                                         setting="household_name", old="a", new="b")
        return {"done": True}

    @app.get("/api/v1/_admin")
    def admin_only():
        from libraryassembler.members import roles

        roles.require(web.current_key().role, roles.Area.CONNECTIONS)
        return {"ok": True}

    ids = {"Ana": add_member(app, "Ana", role="admin"), "Sam": add_member(app, "Sam", role="member")}
    browsers = {}
    for name in ids:
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return app, ids, browsers


def make_key(browser, csrf_token, *, label="agent-laptop", scope="read_only", expiry="never") -> str:
    """Make a key on the account page, as a member does, and read it from the one showing."""
    token = csrf_token(browser, "/account")
    response = browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope,
                                                   "expiry": expiry})
    assert response.status_code == 303, response.get_data(as_text=True)
    page = browser.get("/account").get_data(as_text=True)
    found = KEY_SHAPE.findall(page)
    assert len(found) == 1, page
    return found[0]


def call(app, key: str | None, method: str = "GET", path: str = "/api/v1/me", **environ):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return app.test_client().open(path, method=method, headers=headers, environ_overrides=environ)


def stored(app) -> list[StoredKey]:
    with app.app_context(), session_scope(app) as session:
        return list(session.scalars(select(StoredKey).order_by(StoredKey.id)))


# --- the key itself -------------------------------------------------------------------------------------------


def test_a_key_is_la_then_an_8_character_id_then_32_random_bytes_in_url_safe_base64():
    key, key_id, secret_hash = keys.make_key()

    assert KEY_SHAPE.fullmatch(key)
    assert key.startswith("la_" + key_id + "_") and len(key_id) == 8 and key_id.isalnum()
    assert len(key.split("_", 2)[2]) == 43
    assert secret_hash == hashlib.sha256(key.split("_", 2)[2].encode()).hexdigest()


def test_keys_do_not_repeat():
    made = [keys.make_key()[0] for _ in range(500)]

    assert len(set(made)) == 500


def test_the_key_the_gitleaks_rule_looks_for_is_the_key_this_makes():
    import tomllib
    from pathlib import Path

    rule = tomllib.loads((Path(__file__).resolve().parents[1] / ".gitleaks.toml").read_text())["rules"][0]

    assert re.search(rule["regex"], keys.make_key()[0])


# --- made and shown once on the account page ------------------------------------------------------------------------


def test_a_member_makes_a_key_with_a_label_scope_and_expiry_and_sees_it_once(house, csrf_token):
    app, ids, browsers = house

    key = make_key(browsers["Sam"], csrf_token, label="agent-laptop", scope="read_write", expiry="90d")

    page = browsers["Sam"].get("/account").get_data(as_text=True)
    assert key not in page and "Copy this key now" not in page  # the second look has no key
    [row] = stored(app)
    assert (row.label, row.scope, row.member_id) == ("agent-laptop", "read_write", ids["Sam"])
    assert row.expires_at - row.created_at == timedelta(days=90)
    assert "agent-laptop" in page and row.key_id in page and "read-write" in page


def test_the_key_is_shown_on_the_page_after_a_redirect_and_the_page_is_never_cached(house, csrf_token):
    app, ids, browsers = house
    token = csrf_token(browsers["Sam"], "/account")

    response = browsers["Sam"].post("/account/keys", data={"csrf_token": token, "label": "x"})
    shown = browsers["Sam"].get("/account")

    assert response.status_code == 303 and response.headers["Location"] == "/account#api-keys"
    assert KEY_SHAPE.search(shown.get_data(as_text=True))
    assert shown.headers["Cache-Control"] == "no-store"
    assert KEY_SHAPE.search(browsers["Sam"].get("/account").get_data(as_text=True)) is None


def test_the_key_is_not_in_the_cookie_the_database_the_history_or_the_flash(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    secret = key.split("_", 2)[2]

    cookie = browsers["Sam"].get_cookie("libraryassembler_session").value
    held = app.session_interface.get_signing_serializer(app).loads(cookie)
    with app.app_context(), session_scope(app) as session:
        everything = str(held) + " ".join(str(row.__dict__) for row in session.scalars(select(StoredKey)))
        everything += " ".join(str(entity.attributes) for entity in session.scalars(select(Entity)))
        everything += str(history.activity_log(session).items)
        everything += " ".join(agent.name + agent.reference for agent in session.scalars(select(Agent)))
        columns = session.execute(text("select * from api_key")).fetchall()
    assert key not in everything and secret not in everything and secret not in str(columns)


def test_only_the_key_id_and_a_sha256_hash_of_the_secret_are_stored(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)

    [row] = stored(app)

    assert key.startswith(f"la_{row.key_id}_")
    assert row.secret_hash == hashlib.sha256(key.split("_", 2)[2].encode()).hexdigest()


def test_the_defaults_are_read_only_and_never_expires(house, csrf_token):
    app, ids, browsers = house
    token = csrf_token(browsers["Sam"], "/account")
    html = browsers["Sam"].get("/account").get_data(as_text=True)

    browsers["Sam"].post("/account/keys", data={"csrf_token": token, "label": "script", "scope": keys.DEFAULT_SCOPE,
                                                "expiry": keys.DEFAULT_EXPIRY})

    [row] = stored(app)
    assert (row.scope, row.expires_at) == ("read_only", None)
    assert keys.DEFAULT_SCOPE.value == "read_only" and keys.DEFAULT_EXPIRY == "never"
    assert '<option value="read_only">' in html and html.index('value="read_only"') < html.index('value="read_write"')
    assert re.search(r'<option value="never">never</option>\s*<option value="1y">', html)  # first in the list


@pytest.mark.parametrize("expiry, days", [("30d", 30), ("90d", 90), ("1y", 365)])
def test_the_expiries_are_30_days_90_days_a_year_or_never(house, csrf_token, expiry, days):
    app, ids, browsers = house
    make_key(browsers["Sam"], csrf_token, expiry=expiry)

    [row] = stored(app)

    assert row.expires_at - row.created_at == timedelta(days=days)


@pytest.mark.parametrize("label, sentence", [
    ("", "cannot be empty"),
    ("   ", "cannot be empty"),
    ("x" * 101, "cannot be longer than 100 characters"),
    ("a\nb", "cannot hold control or invisible characters"),
], ids=["empty", "blank", "too-long", "control-character"])
def test_a_label_that_will_not_do_is_refused_with_the_reason(house, csrf_token, label, sentence):
    app, ids, browsers = house
    token = csrf_token(browsers["Sam"], "/account")

    browsers["Sam"].post("/account/keys", data={"csrf_token": token, "label": label})

    assert f"An API key's label {sentence}." in html.unescape(browsers["Sam"].get("/account").get_data(as_text=True))
    assert stored(app) == []


@pytest.mark.parametrize("field, data", [("scope", {"scope": "admin"}), ("expiry", {"expiry": "2d"})])
def test_a_choice_that_is_not_offered_is_refused(house, csrf_token, field, data):
    app, ids, browsers = house
    token = csrf_token(browsers["Sam"], "/account")

    browsers["Sam"].post("/account/keys", data={"csrf_token": token, "label": "x", **data})

    assert f"The {field} chosen for the key is not one of the choices." in browsers["Sam"].get("/account") \
        .get_data(as_text=True)
    assert stored(app) == []


def test_a_member_sees_only_their_own_keys_on_their_page(house, csrf_token):
    app, ids, browsers = house
    make_key(browsers["Ana"], csrf_token, label="ana-script")
    make_key(browsers["Sam"], csrf_token, label="sam-script")

    sam = browsers["Sam"].get("/account").get_data(as_text=True)

    assert "sam-script" in sam and "ana-script" not in sam


def test_a_member_revokes_their_own_key_and_not_anybody_elses(house, csrf_token):
    app, ids, browsers = house
    sam_key = make_key(browsers["Sam"], csrf_token, label="sam-script")
    ana_key = make_key(browsers["Ana"], csrf_token, label="ana-script")
    sam_row, ana_row = stored(app)

    refused = browsers["Sam"].post(f"/account/keys/{ana_row.id}/revoke",
                                   data={"csrf_token": csrf_token(browsers["Sam"], "/account")})
    assert refused.status_code == 404 and call(app, ana_key).status_code == 200
    done = browsers["Sam"].post(f"/account/keys/{sam_row.id}/revoke",
                                data={"csrf_token": csrf_token(browsers["Sam"], "/account")})

    assert done.status_code == 303
    assert call(app, sam_key).status_code == 401
    assert "The key “sam-script” is revoked." in browsers["Sam"].get("/account").get_data(as_text=True)


def test_revoking_twice_changes_nothing_the_second_time(house, csrf_token):
    app, ids, browsers = house
    make_key(browsers["Sam"], csrf_token)
    [row] = stored(app)
    path = f"/account/keys/{row.id}/revoke"

    browsers["Sam"].post(path, data={"csrf_token": csrf_token(browsers["Sam"], "/account")})
    first = stored(app)[0].revoked_at
    browsers["Sam"].post(path, data={"csrf_token": csrf_token(browsers["Sam"], "/account")})

    assert stored(app)[0].revoked_at == first
    with app.app_context(), session_scope(app) as session:
        assert [item.kind for item in history.activity_log(session, kind=ActivityKind.API_KEY_REVOKED).items] == [
            "api_key_revoked"]


def test_the_account_forms_for_keys_need_the_form_token(house):
    app, ids, browsers = house

    assert browsers["Sam"].post("/account/keys", data={"label": "x"}).status_code == 400
    assert browsers["Sam"].post("/account/keys/1/revoke").status_code == 400


# --- bearer authentication ------------------------------------------------------------------------------------------


def test_a_key_in_the_authorization_header_acts_as_its_member(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, label="agent-laptop", expiry="1y")

    response = call(app, key)

    assert response.status_code == 200
    body = response.get_json()
    assert body["member"] == {"name": "Sam", "role": "member"}
    assert body["key"]["label"] == "agent-laptop" and body["key"]["scope"] == "read_only"
    assert body["key"]["key_id"] == key.split("_")[1] and key not in str(body)
    assert body["key"]["expires_at"] is not None


def test_a_call_with_no_key_is_refused_with_the_reason_and_the_scheme_to_use(house):
    app, ids, browsers = house

    response = call(app, None)

    assert response.status_code == 401
    assert response.get_json()["reason"] == "api_key_missing"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_the_scheme_name_is_not_case_sensitive_and_another_scheme_is_no_key(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    client = app.test_client()

    assert client.get("/api/v1/me", headers={"Authorization": f"bearer {key}"}).status_code == 200
    assert client.get("/api/v1/me", headers={"Authorization": f"Basic {key}"}).get_json()["reason"] == \
        "api_key_missing"
    assert client.get("/api/v1/me", headers={"Authorization": key}).get_json()["reason"] == "api_key_missing"


def test_a_key_in_a_query_string_or_a_cookie_is_not_a_key(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    client = app.test_client()
    client.set_cookie("authorization", f"Bearer {key}")

    assert client.get(f"/api/v1/me?key={key}&api_key={key}&access_token={key}").status_code == 401


def test_a_session_cookie_is_never_a_credential_for_the_api_so_it_has_no_csrf_to_forge(house):
    app, ids, browsers = house

    assert browsers["Sam"].get("/api/v1/me").status_code == 401
    assert browsers["Sam"].post("/api/v1/_probe").status_code == 401  # refused for its key, not for a form token


@pytest.mark.parametrize("bad", ["la_AbCd1234_" + "x" * 43, "la_short_" + "x" * 43, "nonsense", "la_" + "x" * 60,
                                 "la_AbCd1234_" + "x" * 42], ids=["unknown-id", "short-id", "nonsense", "no-id",
                                                                  "short-secret"])
def test_a_key_that_is_not_recognised_is_refused(house, bad):
    app, ids, browsers = house

    response = call(app, bad)

    assert response.status_code == 401 and response.get_json()["reason"] == "api_key_invalid"


def test_a_right_id_with_a_wrong_secret_is_refused(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    forged = key[:-4] + ("AAAA" if not key.endswith("AAAA") else "BBBB")

    assert call(app, forged).get_json()["reason"] == "api_key_invalid"


def test_the_secret_is_compared_with_compare_digest(house):
    import inspect

    assert "hmac.compare_digest" in inspect.getsource(keys.authenticate)


def test_a_revoked_key_is_refused_with_its_reason(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    browsers["Sam"].post(f"/account/keys/{stored(app)[0].id}/revoke",
                         data={"csrf_token": csrf_token(browsers["Sam"], "/account")})

    response = call(app, key)

    assert response.status_code == 401
    body = response.get_json()
    assert body["reason"] == "api_key_revoked" and body["details"]["key_id"] == key.split("_")[1]
    assert "was revoked on" in body["detail"]


def test_an_expired_key_is_refused_with_its_reason(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, expiry="30d")
    with app.app_context(), session_scope(app) as session:
        session.scalars(select(StoredKey)).one().expires_at = datetime.now(timezone.utc) - timedelta(days=1)

    response = call(app, key)

    assert response.status_code == 401 and response.get_json()["reason"] == "api_key_expired"


def test_a_key_works_until_the_moment_it_expires_and_not_from_then(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, expiry="30d")

    with app.app_context(), session_scope(app) as session:
        expires = session.scalars(select(StoredKey)).one().expires_at
        assert keys.authenticate(session, f"Bearer {key}", "10.0.0.1", expires - timedelta(seconds=1)).label
        with pytest.raises(Exception) as refused:
            keys.authenticate(session, f"Bearer {key}", "10.0.0.1", expires)

    assert refused.value.code == "api_key_expired"


# --- scope and role ---------------------------------------------------------------------------------------------


def test_a_read_only_key_reads_and_is_refused_a_write(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, label="reader", scope="read_only")

    assert call(app, key, "GET", "/api/v1/_probe").status_code == 200
    response = call(app, key, "POST", "/api/v1/_probe")

    assert response.status_code == 403
    body = response.get_json()
    assert body["reason"] == "api_scope_too_small"
    assert body["details"] == {"key_id": key.split("_")[1], "scope": "read-only", "required": "read-write"}
    assert f"The API key {key.split('_')[1]} is read-only and cannot do this; it would need to be read-write." == \
        body["detail"]


def test_a_read_write_key_may_write(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, scope="read_write")

    assert call(app, key, "POST", "/api/v1/_probe").status_code == 200


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "POST"])
def test_every_way_of_changing_something_needs_a_read_write_key(house, csrf_token, method):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, scope="read_only")

    assert call(app, key, method, "/api/v1/_probe").get_json()["reason"] == "api_scope_too_small"


def test_a_key_acts_with_its_members_role_at_the_moment_of_use(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    assert call(app, key).get_json()["member"]["role"] == "member"

    with app.app_context(), session_scope(app) as session:
        service.change_role(session, Acting.of(session.get(Member, ids["Ana"])), ids["Sam"], "admin")

    assert call(app, key).get_json()["member"]["role"] == "admin"
    with app.app_context(), session_scope(app) as session:
        service.change_role(session, Acting.of(session.get(Member, ids["Ana"])), ids["Sam"], "member")
    assert call(app, key).get_json()["member"]["role"] == "member"


def test_the_role_check_a_key_meets_is_the_one_the_pages_use(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, scope="read_write")

    response = call(app, key, path="/api/v1/_admin")

    assert response.status_code == 403 and response.get_json()["reason"] == "role_admin_only"


# --- voided ----------------------------------------------------------------------------------------------------


def test_removing_a_member_voids_their_keys(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    with app.app_context(), session_scope(app) as session:
        service.remove_member(session, Acting.command_line(), ids["Sam"])

    response = call(app, key)

    assert response.status_code == 401 and response.get_json()["reason"] == "api_key_revoked"


def test_an_admin_resetting_a_password_voids_that_members_keys_and_not_others(house, csrf_token):
    app, ids, browsers = house
    sam_key = make_key(browsers["Sam"], csrf_token, label="sam")
    ana_key = make_key(browsers["Ana"], csrf_token, label="ana")

    browsers["Ana"].post(f"/settings/members/{ids['Sam']}/password",
                         data={"csrf_token": csrf_token(browsers["Ana"], "/settings/members"),
                               "password": "a brand new longer passphrase"})

    assert call(app, sam_key).get_json()["reason"] == "api_key_revoked"
    assert call(app, ana_key).status_code == 200


def test_a_members_own_password_change_leaves_their_keys_working(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)

    browsers["Sam"].post("/account/password", data={"csrf_token": csrf_token(browsers["Sam"], "/account"),
                                                    "current_password": PASSWORD,
                                                    "new_password": "a brand new longer passphrase"})

    assert call(app, key).status_code == 200  # spec 4.15 and ADR 0009: removal and an admin's reset void keys


def test_voiding_is_recorded_once_per_key_under_who_did_it(house, csrf_token):
    app, ids, browsers = house
    make_key(browsers["Sam"], csrf_token, label="one")
    make_key(browsers["Sam"], csrf_token, label="two")
    with app.app_context(), session_scope(app) as session:
        service.remove_member(session, Acting.command_line(), ids["Sam"])
        items = history.activity_log(session, kind=ActivityKind.API_KEY_REVOKED).items

    assert [(item.by, item.through) for item in items] == [("cli", "cli"), ("cli", "cli")]


# --- last used --------------------------------------------------------------------------------------------------


def test_last_used_is_set_when_a_key_is_used_and_shown_on_the_page(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    assert stored(app)[0].last_used_at is None
    assert "never" in browsers["Sam"].get("/account").get_data(as_text=True)

    call(app, key)

    used = stored(app)[0].last_used_at
    assert used is not None and abs(datetime.now(timezone.utc) - used) < timedelta(minutes=1)
    assert used.strftime("%Y-%m-%d") in browsers["Sam"].get("/account").get_data(as_text=True)


def test_last_used_is_written_at_most_once_a_minute_per_key(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    call(app, key)
    first = stored(app)[0].last_used_at
    call(app, key)

    assert stored(app)[0].last_used_at == first


def test_a_key_unused_for_90_days_is_flagged_and_a_recent_one_is_not(house, csrf_token):
    app, ids, browsers = house
    make_key(browsers["Sam"], csrf_token, label="old")
    make_key(browsers["Sam"], csrf_token, label="new")
    old, new = stored(app)
    with app.app_context(), session_scope(app) as session:
        session.get(StoredKey, old.id).created_at = datetime.now(timezone.utc) - timedelta(days=91)
        session.get(StoredKey, new.id).last_used_at = datetime.now(timezone.utc) - timedelta(days=89)
        session.get(StoredKey, new.id).created_at = datetime.now(timezone.utc) - timedelta(days=200)

    info = {key.label: key for key in _keys_of(app, ids["Sam"])}

    assert info["old"].stale and not info["new"].stale
    assert "(unused for 90 days)" in browsers["Sam"].get("/account").get_data(as_text=True)


def _keys_of(app, member_id):
    with app.app_context(), session_scope(app) as session:
        return keys.keys_of(session, member_id)


# --- admins -----------------------------------------------------------------------------------------------------


def test_an_admin_sees_every_members_keys_and_never_a_key(house, csrf_token):
    app, ids, browsers = house
    sam_key = make_key(browsers["Sam"], csrf_token, label="sam-script", scope="read_write", expiry="1y")
    make_key(browsers["Ana"], csrf_token, label="ana-script")

    page = browsers["Ana"].get("/settings/members").get_data(as_text=True)

    assert "sam-script" in page and "ana-script" in page and "read-write" in page
    assert sam_key not in page and sam_key.split("_", 2)[2] not in page
    assert KEY_SHAPE.search(page) is None


def test_an_admin_revokes_any_members_key(house, csrf_token):
    app, ids, browsers = house
    sam_key = make_key(browsers["Sam"], csrf_token, label="sam-script")
    [row] = stored(app)

    response = browsers["Ana"].post(f"/settings/members/keys/{row.id}/revoke",
                                    data={"csrf_token": csrf_token(browsers["Ana"], "/settings/members")})

    assert response.status_code == 303
    assert call(app, sam_key).get_json()["reason"] == "api_key_revoked"
    assert "Sam's key “sam-script” is revoked." in html.unescape(
        browsers["Ana"].get("/settings/members").get_data(as_text=True))


def test_a_plain_member_cannot_see_the_households_keys_or_revoke_through_the_admin_route(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Ana"], csrf_token, label="ana-script")
    [row] = stored(app)

    assert browsers["Sam"].get("/settings/members").status_code == 403
    response = browsers["Sam"].post(f"/settings/members/keys/{row.id}/revoke",
                                    data={"csrf_token": csrf_token(browsers["Sam"], "/account")})

    assert response.status_code == 403 and call(app, key).status_code == 200


# --- failed keys are slowed per address ----------------------------------------------------------------------------


def test_five_failed_keys_slow_that_address_and_even_a_good_key_waits(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    for _ in range(5):
        assert call(app, "la_AbCd1234_" + "x" * 43, REMOTE_ADDR="203.0.113.9").status_code == 401

    slowed = call(app, key, REMOTE_ADDR="203.0.113.9")
    elsewhere = call(app, key, REMOTE_ADDR="203.0.113.10")

    assert slowed.status_code == 429 and slowed.get_json()["reason"] == "attempts_slowed"
    assert int(slowed.headers["Retry-After"]) >= 1
    assert elsewhere.status_code == 200


def test_a_revoked_or_an_expired_key_counts_as_a_failed_key(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token)
    browsers["Sam"].post(f"/account/keys/{stored(app)[0].id}/revoke",
                         data={"csrf_token": csrf_token(browsers["Sam"], "/account")})
    for _ in range(5):
        call(app, key, REMOTE_ADDR="203.0.113.9")

    assert call(app, key, REMOTE_ADDR="203.0.113.9").status_code == 429


def test_a_request_with_no_key_is_not_a_failed_key(house):
    app, ids, browsers = house
    for _ in range(10):
        call(app, None, REMOTE_ADDR="203.0.113.9")

    assert call(app, None, REMOTE_ADDR="203.0.113.9").get_json()["reason"] == "api_key_missing"


def test_failed_keys_do_not_slow_signing_in_from_the_same_address(house, csrf_token, sign_in):
    app, ids, browsers = house
    for _ in range(5):
        call(app, "la_AbCd1234_" + "x" * 43, REMOTE_ADDR="203.0.113.9")

    client = app.test_client()
    response = client.post("/sign-in", data={"csrf_token": csrf_token(client), "name": "Sam", "password": PASSWORD},
                           environ_overrides={"REMOTE_ADDR": "203.0.113.9"})

    assert response.headers["Location"] == "/"
    with app.app_context(), session_scope(app) as session:
        assert throttle.wait(session, (throttle.API_ADDRESS, "203.0.113.9")) > 0


def test_the_slowdown_uses_the_forwarded_address_only_from_a_listed_proxy(make_ready_app, add_member, sign_in):
    app = make_ready_app("proxied-keys", trusted_proxies=("10.0.0.5",))
    add_member(app, "Sam", role="member")
    client = app.test_client()
    sign_in(client, "Sam")

    for _ in range(5):
        call(app, "la_AbCd1234_" + "x" * 43, REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="203.0.113.9")

    with app.app_context(), session_scope(app) as session:
        assert throttle.wait(session, (throttle.API_ADDRESS, "203.0.113.9")) > 0
        assert throttle.wait(session, (throttle.API_ADDRESS, "10.0.0.5")) == 0


# --- rate limit ---------------------------------------------------------------------------------------------------


def test_a_key_is_limited_to_120_a_minute_by_default(house):
    from libraryassembler.api import limits

    assert (limits.DEFAULT_LIMIT, limits.WINDOW) == (120, 60)


def test_going_over_the_limit_is_refused_with_the_reason_and_a_retry_after(house, csrf_token):
    app, ids, browsers = house
    app.config["API_RATE_LIMIT"] = 3
    key = make_key(browsers["Sam"], csrf_token)

    codes = [call(app, key).status_code for _ in range(4)]
    refused = call(app, key)

    assert codes == [200, 200, 200, 429] and refused.status_code == 429
    body = refused.get_json()
    assert body["reason"] == "api_rate_limited"
    assert body["details"]["limit"] == 3 and body["details"]["window"] == 60
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert refused.mimetype == "application/problem+json"


def test_the_limit_is_per_key_so_another_key_is_not_held_back(house, csrf_token):
    app, ids, browsers = house
    app.config["API_RATE_LIMIT"] = 2
    sam_key = make_key(browsers["Sam"], csrf_token)
    ana_key = make_key(browsers["Ana"], csrf_token)

    [call(app, sam_key) for _ in range(3)]

    assert call(app, sam_key).status_code == 429
    assert call(app, ana_key).status_code == 200


def test_the_open_routes_are_not_counted_against_anybody(house):
    app, ids, browsers = house
    app.config["API_RATE_LIMIT"] = 1

    assert [app.test_client().get("/api/v1/health").status_code for _ in range(5)] == [200] * 5


# --- recorded -------------------------------------------------------------------------------------------------------


def test_what_is_done_through_a_key_is_recorded_as_the_member_through_the_keys_label(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, label="agent-laptop", scope="read_write")

    call(app, key, "POST", "/api/v1/_probe")

    with app.app_context(), session_scope(app) as session:
        [item] = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items
        agents = session.scalars(select(Agent).where(Agent.kind == "api_key")).all()
    assert item.by == "Sam, through key agent-laptop"
    assert (item.through, item.responsible.name, item.key.name, item.key.reference) == (
        "api", "Sam", "agent-laptop", key.split("_")[1])
    assert [(agent.name, agent.reference) for agent in agents] == [("agent-laptop", key.split("_")[1])]
    assert key.split("_", 2)[2] not in str(item)


def test_the_members_history_filter_includes_what_their_keys_did(house, csrf_token):
    app, ids, browsers = house
    key = make_key(browsers["Sam"], csrf_token, scope="read_write")
    call(app, key, "POST", "/api/v1/_probe")

    with app.app_context(), session_scope(app) as session:
        kinds = [item.kind for item in history.activity_log(session, member=ids["Sam"]).items]

    assert "settings_change" in kinds and "api_key_created" in kinds


def test_making_and_revoking_a_key_are_recorded_without_the_key(house, csrf_token):
    app, ids, browsers = house
    make_key(browsers["Sam"], csrf_token, label="agent-laptop")
    browsers["Sam"].post(f"/account/keys/{stored(app)[0].id}/revoke",
                         data={"csrf_token": csrf_token(browsers["Sam"], "/account")})

    with app.app_context(), session_scope(app) as session:
        items = [(item.kind, item.by, item.through) for item in history.activity_log(
            session, member=ids["Sam"]).items if item.kind.startswith("api_key")]
        versions = [entity.attributes for entity in session.scalars(select(Entity).where(
            Entity.kind == "api_key").order_by(Entity.id))]

    assert items == [("api_key_revoked", "Sam", "web"), ("api_key_created", "Sam", "web")]
    assert [version["revoked"] for version in versions] == [False, True]
    assert all(version["label"] == "agent-laptop" and len(version["key_id"]) == 8 for version in versions)


def test_the_api_document_lists_me_and_its_refusals(house):
    app, ids, browsers = house

    document = app.test_client().get("/api/v1/openapi.json").get_json()

    assert "/api/v1/me" in document["paths"]
    assert document["paths"]["/api/v1/me"]["get"]["operationId"] == "getMe"
