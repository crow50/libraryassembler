"""Sign-in, sessions and CSRF (#86, spec 4.1 and 4.15).

The ticket's tests: a short or listed password is refused (``test_passwords``); a good one signs in; remember-me lasts
30 days; bumping the session counter voids existing sessions; a form post without a CSRF token is refused. Around
them: sign-in is always required, the refusal does not say which of name and password was wrong, the cookie's flags,
and the API never reads the session.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie

import pytest
from libraryassembler import AppConfig, create_app
from libraryassembler.database import session_scope
from libraryassembler.members import Acting, Member, auth, passwords, service, sessions
from libraryassembler.refusal import Refusal
from sqlalchemy import select

COOKIE = "libraryassembler_session"
WRONG = "The name or the password is not right."


class Clock:
    """A clock the sessions read, which a test can move."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(sessions, "_now", clock)
    return clock


@pytest.fixture
def app(ready_app, add_member):
    add_member(ready_app, "Ana", role="admin")
    return ready_app


def cookie_of(response, name: str = COOKIE) -> SimpleCookie:
    jar = SimpleCookie()
    for header in response.headers.getlist("Set-Cookie"):
        if header.startswith(name + "="):
            jar.load(header)
    return jar


def is_signed_in(client) -> bool:
    return client.get("/").status_code == 200


# --- sign-in is always required -----------------------------------------------------------------------------------


def test_a_page_asks_the_signed_out_to_sign_in_first(app):
    response = app.test_client().get("/")

    assert response.status_code == 303
    assert response.headers["Location"] == "/sign-in?next=%2F"


def test_a_page_that_does_not_exist_is_not_found_for_anybody(app):
    assert app.test_client().get("/no/such/page").status_code == 404


def test_the_page_asked_for_is_remembered_so_signing_in_leads_there(app):
    client = app.test_client()

    assert client.get("/?kind=book").headers["Location"] == "/sign-in?next=%2F%3Fkind%3Dbook"
    page = client.get("/sign-in?next=/%3Fkind%3Dbook").get_data(as_text=True)
    assert 'name="next" value="/?kind=book"' in page


def test_the_sign_in_page_and_the_packages_own_files_need_no_sign_in(app):
    client = app.test_client()

    assert client.get("/sign-in").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_a_form_post_by_somebody_signed_out_is_sent_to_sign_in_not_run(app, csrf_token):
    client = app.test_client()
    token = csrf_token(client)

    response = client.post("/sign-out", data={"csrf_token": token})

    assert response.status_code == 303
    assert response.headers["Location"] == "/sign-in"


def test_there_is_no_anonymous_mode_even_on_the_local_network(app):
    response = app.test_client().get("/", environ_overrides={"REMOTE_ADDR": "192.168.1.20"})

    assert response.status_code == 303


def test_the_sign_in_page_is_a_plain_form_with_no_menu(app):
    html = app.test_client().get("/sign-in").get_data(as_text=True)

    assert '<form method="post" action="/sign-in">' in html
    assert 'type="password"' in html and 'autocomplete="current-password"' in html
    assert 'class="menu"' not in html
    assert html.count("<script") == 1 and "/static/vendor/htmx/htmx.min.js" in html  # only vendored htmx, as ever


# --- signing in ---------------------------------------------------------------------------------------------------


def test_a_good_password_signs_in_and_leads_to_the_home_page(app, sign_in):
    client = app.test_client()

    response = sign_in(client, "Ana")

    assert response.status_code == 303
    assert response.headers["Location"] == "/"
    page = client.get("/")
    assert page.status_code == 200
    assert "Ana" in page.get_data(as_text=True)


def test_the_name_is_matched_in_any_case(app, sign_in):
    client = app.test_client()

    assert sign_in(client, "  ANA ").status_code == 303


def test_a_wrong_password_is_refused_on_the_form_with_the_reason(app, sign_in):
    client = app.test_client()

    response = sign_in(client, "Ana", "not the password at all")

    assert response.status_code == 303
    assert response.headers["Location"].startswith("/sign-in")
    page = client.get("/sign-in").get_data(as_text=True)
    assert not is_signed_in(client)
    followed = client.get(response.headers["Location"]).get_data(as_text=True)
    assert WRONG in followed or WRONG in page


def test_the_refusal_is_the_same_for_a_name_nobody_has(app, sign_in):
    wrong_password, no_such_member = app.test_client(), app.test_client()

    first = sign_in(wrong_password, "Ana", "not the password at all")
    second = sign_in(no_such_member, "Nobody", "not the password at all")

    assert first.status_code == second.status_code == 303
    assert first.headers["Location"] == second.headers["Location"]
    for client in (wrong_password, no_such_member):
        assert WRONG in client.get("/sign-in").get_data(as_text=True)


def test_a_name_nobody_has_still_costs_the_time_of_a_check(app, sign_in, monkeypatch):
    spent = []
    monkeypatch.setattr(passwords, "verify_nothing", lambda password: spent.append(password))

    sign_in(app.test_client(), "Nobody", "not the password at all")

    assert spent == ["not the password at all"]


def test_a_removed_member_cannot_sign_in(app, add_member, sign_in):
    sam = add_member(app, "Sam", role="member")
    with app.app_context(), session_scope(app) as session:
        service.remove_member(session, Acting.command_line(), sam)

    client = app.test_client()
    sign_in(client, "Sam")

    assert not is_signed_in(client)


def test_signing_in_replaces_a_hash_made_at_older_settings(app):
    with app.app_context(), session_scope(app) as session:
        member = service.find(session, "Ana")
        app.config[passwords.PARAMS_KEY] = {"time_cost": 2, "memory_cost": 8, "parallelism": 1}
        member.password_hash = passwords.hash_password("correct horse battery staple")
        old = member.password_hash
        app.config[passwords.PARAMS_KEY] = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}

        assert auth.sign_in(session, "Ana", "correct horse battery staple") is member

        assert member.password_hash != old and not passwords.needs_rehash(member.password_hash)


def test_signing_in_service_refuses_with_one_reason(app):
    with app.app_context(), session_scope(app) as session:
        for name, password in (("Ana", "wrong password here"), ("Nobody", "wrong password here")):
            with pytest.raises(Refusal) as refused:
                auth.sign_in(session, name, password)
            assert refused.value.code == "sign_in_refused" and refused.value.detail == WRONG


def test_somebody_already_signed_in_is_not_shown_the_form_again(app, sign_in):
    client = app.test_client()
    sign_in(client)

    assert client.get("/sign-in").headers["Location"] == "/"


@pytest.mark.parametrize("target, lands", [
    ("/wanted", "/wanted"),
    ("/wanted?kind=book", "/wanted?kind=book"),
    ("//evil.example/x", "/"),
    ("https://evil.example/x", "/"),
    ("/\\evil.example", "/"),
    ("javascript:alert(1)", "/"),
    ("wanted", "/"),
    ("", "/"),
])
def test_signing_in_never_leads_to_another_host(app, csrf_token, target, lands):
    client = app.test_client()
    data = {"csrf_token": csrf_token(client), "name": "Ana", "password": "correct horse battery staple",
            "next": target}

    response = client.post("/sign-in", data=data)

    assert response.headers["Location"] == lands


# --- the session cookie -------------------------------------------------------------------------------------------


def test_the_session_cookie_is_not_readable_by_scripts_and_not_sent_across_sites(app, sign_in):
    response = sign_in(app.test_client())
    morsel = cookie_of(response)[COOKIE]

    assert morsel["httponly"] is True
    assert morsel["samesite"] == "Lax"
    assert not morsel["secure"]


def test_the_cookie_is_secure_when_the_base_url_is_https(new_database_url):
    secure = create_app(AppConfig(database_url=new_database_url("https"), testing=True, secret_key="x",
                                  base_url="https://home.example/library"))
    plain = create_app(AppConfig(database_url=new_database_url("http"), testing=True, secret_key="x",
                                 base_url="http://nas.local:8000"))

    assert secure.config["SESSION_COOKIE_SECURE"] is True
    assert plain.config["SESSION_COOKIE_SECURE"] is False


def test_the_cookie_holds_who_and_which_counter_and_nothing_secret(app, sign_in):
    client = app.test_client()
    sign_in(client, "Ana")
    held = app.session_interface.get_signing_serializer(app).loads(client.get_cookie(COOKIE).value)

    assert set(held) - {"csrf_token", "_permanent"} == {"member"}
    assert set(held["member"]) == {"id", "counter", "issued", "remember"}
    assert "correct horse" not in str(held) and "argon2" not in str(held)


def test_without_remember_me_the_cookie_ends_with_the_browser(app, sign_in):
    morsel = cookie_of(sign_in(app.test_client(), remember=False))[COOKIE]

    assert not morsel["expires"] and not morsel["max-age"]


def test_remember_me_keeps_the_cookie_for_30_days(app, sign_in):
    morsel = cookie_of(sign_in(app.test_client(), remember=True))[COOKIE]

    assert morsel["max-age"] == str(30 * 24 * 3600) or abs(int(morsel["max-age"] or 0) - 30 * 24 * 3600) < 5 \
        or morsel["expires"]
    expires = datetime.strptime(morsel["expires"], "%a, %d %b %Y %H:%M:%S GMT").replace(tzinfo=timezone.utc)
    assert abs((expires - datetime.now(timezone.utc)) - timedelta(days=30)) < timedelta(minutes=5)


def test_a_remembered_session_holds_for_30_days_and_not_beyond(app, sign_in, clock):
    client = app.test_client()
    sign_in(client, remember=True)

    clock.advance(days=29, hours=23)
    assert is_signed_in(client)
    clock.advance(hours=2)
    assert not is_signed_in(client)


def test_a_session_without_remember_me_is_honoured_for_a_day_and_no_longer(app, sign_in, clock):
    client = app.test_client()
    sign_in(client)

    clock.advance(hours=23)
    assert is_signed_in(client)
    clock.advance(hours=2)
    assert not is_signed_in(client)


def test_signing_out_ends_the_session_on_this_browser(app, sign_in, csrf_token):
    client = app.test_client()
    sign_in(client)

    response = client.post("/sign-out", data={"csrf_token": csrf_token(client, "/")})

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")
    assert not is_signed_in(client)
    assert "You are signed out." in client.get("/sign-in").get_data(as_text=True)


def test_signing_out_by_following_a_link_does_nothing(app, sign_in):
    client = app.test_client()
    sign_in(client)

    assert client.get("/sign-out").status_code == 405
    assert is_signed_in(client)


# --- the session counter ------------------------------------------------------------------------------------------


def _bump(app, name: str = "Ana") -> None:
    with app.app_context(), session_scope(app) as session:
        member = session.scalars(select(Member).where(Member.name == name)).one()
        member.session_counter += 1


def test_raising_the_session_counter_voids_every_session_the_member_has(app, sign_in):
    laptop, phone = app.test_client(), app.test_client()
    sign_in(laptop)
    sign_in(phone, remember=True)
    assert is_signed_in(laptop) and is_signed_in(phone)

    _bump(app)

    assert not is_signed_in(laptop)
    assert not is_signed_in(phone)


def test_a_voided_session_is_dropped_and_signing_in_again_works(app, sign_in):
    client = app.test_client()
    sign_in(client)
    _bump(app)
    assert not is_signed_in(client)

    sign_in(client)

    assert is_signed_in(client)


def test_the_counter_of_one_member_leaves_other_members_signed_in(app, add_member, sign_in):
    add_member(app, "Sam", role="member")
    ana, sam = app.test_client(), app.test_client()
    sign_in(ana)
    sign_in(sam, "Sam")

    _bump(app, "Ana")

    assert not is_signed_in(ana)
    assert is_signed_in(sam)


def test_removing_a_member_signs_them_out(app, add_member, sign_in):
    sam_id = add_member(app, "Sam", role="member")
    client = app.test_client()
    sign_in(client, "Sam")

    with app.app_context(), session_scope(app) as session:
        service.remove_member(session, Acting.command_line(), sam_id)

    assert not is_signed_in(client)


def test_a_cookie_that_was_tampered_with_is_no_session(app, sign_in):
    client = app.test_client()
    sign_in(client)
    cookie = client.get_cookie(COOKIE)
    client.set_cookie(COOKIE, cookie.value[:-3] + "AAA")

    assert not is_signed_in(client)


def test_a_session_for_a_member_that_does_not_exist_is_no_session(app):
    client = app.test_client()
    with client.session_transaction() as held:
        held["member"] = {"id": 999, "counter": 0, "issued": datetime.now(timezone.utc).timestamp(),
                          "remember": True}

    assert not is_signed_in(client)


@pytest.mark.parametrize("junk", [None, "x", [], {"id": "a"}, {"id": 1, "counter": 0, "issued": "never",
                                                               "remember": True}])
def test_a_session_of_the_wrong_shape_is_no_session(app, junk):
    client = app.test_client()
    with client.session_transaction() as held:
        held["member"] = junk

    assert not is_signed_in(client)


# --- CSRF ---------------------------------------------------------------------------------------------------------


def test_a_form_post_without_a_csrf_token_is_refused(app):
    client = app.test_client()

    response = client.post("/sign-in", data={"name": "Ana", "password": "correct horse battery staple"})

    assert response.status_code == 400
    html = response.get_data(as_text=True)
    assert "security token was missing or out of date" in html
    assert not is_signed_in(client)


def test_a_form_post_with_a_wrong_token_is_refused(app):
    client = app.test_client()
    client.get("/sign-in")

    response = client.post("/sign-in", data={"csrf_token": "forged", "name": "Ana",
                                             "password": "correct horse battery staple"})

    assert response.status_code == 400
    assert not is_signed_in(client)


def test_a_token_from_another_browsers_session_is_refused(app, csrf_token):
    mine, theirs = app.test_client(), app.test_client()
    stolen = csrf_token(theirs)
    csrf_token(mine)

    response = mine.post("/sign-in", data={"csrf_token": stolen, "name": "Ana",
                                           "password": "correct horse battery staple"})

    assert response.status_code == 400


def test_signing_out_needs_the_token_too(app, sign_in):
    client = app.test_client()
    sign_in(client)

    response = client.post("/sign-out")

    assert response.status_code == 400
    assert is_signed_in(client)


def test_the_token_made_before_sign_in_does_not_carry_over_after_it(app, csrf_token):
    client = app.test_client()
    before = csrf_token(client)
    client.post("/sign-in", data={"csrf_token": before, "name": "Ana", "password": "correct horse battery staple"})

    after = csrf_token(client, "/")

    assert after != before
    assert client.post("/sign-out", data={"csrf_token": before}).status_code == 400


def test_every_form_the_pages_draw_carries_a_token(app, sign_in):
    client = app.test_client()
    sign_in(client)

    for path in ("/", "/sign-in"):
        html = client.get(path, follow_redirects=True).get_data(as_text=True)
        # Every form that changes something has its token; the library's search is a GET and needs none.
        assert html.count('method="post"') == html.count('name="csrf_token"')


def test_a_token_stays_good_as_long_as_the_session_does(app, csrf_token, clock):
    client = app.test_client()
    token = csrf_token(client)
    clock.advance(hours=5)

    response = client.post("/sign-in", data={"csrf_token": token, "name": "Ana",
                                             "password": "correct horse battery staple"})

    assert response.status_code == 303


# --- the API never reads the session ------------------------------------------------------------------------------


@pytest.fixture
def api_app(app, open_routes):
    @app.get("/api/v1/_probe")
    def probe():
        return {"reached": True}

    @app.post("/api/v1/_probe")
    def probe_post():
        return {"reached": True}

    # Opened for the other probes below; this one stays closed.
    return app


def test_an_api_call_with_a_valid_session_cookie_and_no_key_is_refused(api_app, sign_in):
    client = api_app.test_client()
    sign_in(client)
    assert is_signed_in(client)

    response = client.get("/api/v1/_probe")

    assert response.status_code == 401
    assert response.mimetype == "application/problem+json"
    assert response.get_json()["reason"] == "api_key_missing"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_the_api_has_no_csrf_token_and_is_refused_for_its_key_not_its_token(api_app, sign_in):
    client = api_app.test_client()
    sign_in(client)

    response = client.post("/api/v1/_probe")

    assert response.status_code == 401
    assert response.get_json()["reason"] == "api_key_missing"


def test_an_api_route_nobody_marked_public_is_closed_by_default(api_app):
    response = api_app.test_client().get("/api/v1/_probe")

    assert response.status_code == 401


def test_the_health_check_and_the_openapi_document_are_open(app):
    client = app.test_client()

    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/openapi.json").status_code == 200


def test_an_unknown_api_path_is_still_not_found(app):
    assert app.test_client().get("/api/v1/nothing-here").status_code == 404
