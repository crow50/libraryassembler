"""Sign-in through a trusted proxy header (#89, spec 4.1): Authelia, Authentik.

The ticket's tests: the header is ignored when no proxies are listed or the request is from an unlisted address; an
unknown username is refused; an API request with the header and no key is refused. Around them: it signs in an existing
member only and never makes one, the connecting address and not the forwarded one decides, and every member keeps a
password.
"""
from __future__ import annotations

import pytest
from libraryassembler import AppConfig
from libraryassembler.database import session_scope
from libraryassembler.members import Member, proxies, service
from sqlalchemy import func, select

PROXY = "10.0.0.5"
OTHER = "192.168.1.9"


def from_proxy(user: str | None = "Ana", *, remote: str = PROXY, header: str = "Remote-User", **extra) -> dict:
    """The environ a request through a proxy has: where it connected from, and the header the proxy added."""
    environ = {"REMOTE_ADDR": remote, **extra}
    if user is not None:
        environ["HTTP_" + header.upper().replace("-", "_")] = user
    return environ


@pytest.fixture
def behind(make_ready_app, add_member):
    """An app with a proxy listed, and Ana (admin) and Sam (member) as members."""
    app = make_ready_app("behind", trusted_proxies=(PROXY,))
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    return app


def member_count(app) -> int:
    with app.app_context(), session_scope(app) as session:
        return session.scalar(select(func.count(Member.id)))


def home(client, **environ):
    return client.get("/", environ_overrides=environ)


# --- off unless proxies are listed ----------------------------------------------------------------------------------


def test_the_header_is_ignored_when_no_proxies_are_listed(ready_app, add_member):
    add_member(ready_app, "Ana", role="admin")

    response = home(ready_app.test_client(), **from_proxy("Ana"))

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")


def test_the_header_is_ignored_from_an_address_that_is_not_listed(behind):
    response = home(behind.test_client(), **from_proxy("Ana", remote=OTHER))

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")


def test_the_forwarded_address_does_not_make_a_proxy_of_whoever_sent_it(behind):
    response = home(behind.test_client(), **from_proxy("Ana", remote=OTHER, HTTP_X_FORWARDED_FOR=PROXY))

    assert response.status_code == 303


def test_nothing_is_signed_in_by_a_header_from_nowhere_in_particular(behind):
    client = behind.test_client()

    assert home(client, **from_proxy("Ana", remote="10.0.0.6")).status_code == 303  # next to a proxy is not one


# --- on, from a listed proxy -------------------------------------------------------------------------------------


def test_a_listed_proxy_signs_in_the_member_it_names(behind):
    client = behind.test_client()

    response = home(client, **from_proxy("Ana"))

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Ana" in html and 'href="/settings"' in html  # an admin, signed in without a password


def test_the_member_stays_signed_in_on_the_session_it_started(behind):
    client = behind.test_client()
    home(client, **from_proxy("Ana"))

    assert home(client, REMOTE_ADDR=OTHER).status_code == 200  # no header now, and not even from the proxy


def test_the_name_is_matched_in_any_case(behind):
    assert home(behind.test_client(), **from_proxy("sAM")).status_code == 200


def test_a_name_with_accents_arrives_as_utf8_and_matches(make_ready_app, add_member):
    app = make_ready_app("accents", trusted_proxies=(PROXY,))
    add_member(app, "René", role="admin")

    response = home(app.test_client(), **from_proxy("René".encode("utf-8").decode("latin-1")))

    assert response.status_code == 200


def test_a_different_name_from_the_proxy_changes_who_is_signed_in(behind):
    client = behind.test_client()
    home(client, **from_proxy("Ana"))

    response = home(client, **from_proxy("Sam"))

    html = response.get_data(as_text=True)
    assert 'class="who" href="/account">Sam<' in html and 'href="/settings"' not in html


def test_the_sign_in_page_leads_a_proxy_signed_in_member_on(behind):
    response = behind.test_client().get("/sign-in", environ_overrides=from_proxy("Ana"))

    assert response.status_code == 303 and response.headers["Location"] == "/"


def test_an_empty_header_is_no_header(behind):
    response = home(behind.test_client(), **from_proxy("   "))

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")


# --- an existing member only -------------------------------------------------------------------------------------


def test_an_unknown_username_is_refused_and_no_member_is_made(behind):
    before = member_count(behind)
    client = behind.test_client()

    response = home(client, **from_proxy("Mallory"))

    assert response.status_code == 403
    assert "The proxy signed in “Mallory”, who is not a member of this household." in response.get_data(as_text=True)
    assert member_count(behind) == before
    assert home(client, REMOTE_ADDR=OTHER).status_code == 303  # and nothing was signed in


def test_a_removed_member_is_unknown_to_the_proxy_too(behind, add_member):
    with behind.app_context(), session_scope(behind) as session:
        from libraryassembler.members import Acting

        service.remove_member(session, Acting.command_line(), service.find(session, "Sam").id)

    assert home(behind.test_client(), **from_proxy("Sam")).status_code == 403


def test_a_very_long_unknown_name_is_clipped_in_the_refusal(behind):
    response = home(behind.test_client(), **from_proxy("x" * 500))

    assert response.status_code == 403
    assert "x" * 101 not in response.get_data(as_text=True)


def test_every_member_keeps_a_password_and_can_still_use_it(behind, sign_in):
    client = behind.test_client()

    response = sign_in(client, "Sam")

    assert response.headers["Location"] == "/" and home(client).status_code == 200
    with behind.app_context(), session_scope(behind) as session:
        assert all(member.password_hash for member in service.members(session))


def test_an_unknown_name_does_not_close_the_sign_in_page_to_a_person_with_a_password(behind, sign_in):
    client = behind.test_client()

    page = client.get("/sign-in", environ_overrides=from_proxy("Mallory"))

    assert page.status_code == 200 and "Sign in" in page.get_data(as_text=True)


# --- never the API -----------------------------------------------------------------------------------------------


@pytest.fixture
def api_probe(behind):
    @behind.get("/api/v1/_probe")
    def probe():
        return {"reached": True}

    return behind


def test_an_api_request_with_the_header_and_no_key_is_refused(api_probe):
    client = api_probe.test_client()

    response = client.get("/api/v1/_probe", environ_overrides=from_proxy("Ana"))

    assert response.status_code == 401
    assert response.get_json()["reason"] == "api_key_missing"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_the_header_on_an_api_call_starts_no_session_either(api_probe):
    client = api_probe.test_client()
    client.get("/api/v1/_probe", environ_overrides=from_proxy("Ana"))

    assert client.get_cookie("libraryassembler_session") is None
    assert home(client, REMOTE_ADDR=OTHER).status_code == 303


def test_a_proxy_signed_in_browser_still_cannot_call_the_api_without_a_key(api_probe):
    client = api_probe.test_client()
    assert home(client, **from_proxy("Ana")).status_code == 200

    assert client.get("/api/v1/_probe", environ_overrides=from_proxy("Ana")).status_code == 401


def test_the_open_api_routes_stay_open_to_the_proxy_too(behind):
    assert behind.test_client().get("/api/v1/health", environ_overrides=from_proxy("Ana")).status_code == 200


# --- the setting ----------------------------------------------------------------------------------------------------


def test_the_header_name_is_remote_user_unless_the_household_names_another(make_ready_app, add_member):
    assert AppConfig().proxy_header == "Remote-User"
    app = make_ready_app("authentik", trusted_proxies=(PROXY,), proxy_header="X-Authentik-Username")
    add_member(app, "Ana", role="admin")

    assert home(app.test_client(), **from_proxy("Ana")).status_code == 303  # the default name is not this one's
    assert home(app.test_client(), **from_proxy("Ana", header="X-Authentik-Username")).status_code == 200


@pytest.mark.parametrize("name", ["", "Remote User", "Remote_User", "Remote-User:", "-X", "X--Y", "Réd"])
def test_a_header_name_that_is_not_one_stops_startup_and_says_so(name):
    with pytest.raises(ValueError, match="proxy_header .* is not an HTTP header name"):
        AppConfig(proxy_header=name)


def test_the_header_and_the_proxy_are_read_by_the_helpers_the_tests_above_rely_on():
    assert proxies.username_from_header(None) is None
    assert proxies.username_from_header(" Ana ") == "Ana"
    assert proxies.username_from_header("René".encode("utf-8").decode("latin-1")) == "René"
    assert proxies.username_from_header("René") == "René"
