"""Slow repeated failed sign-ins, and trusted proxies (#87, spec 4.1 and section 8).

The ticket's tests: the delay grows and caps as specified, per account and per address; a forged forwarded header from
an unlisted address is ignored; one from a listed proxy is used.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import AppConfig, create_app
from libraryassembler.database import session_scope
from libraryassembler.members import auth, proxies, throttle
from libraryassembler.members.throttle import SIGN_IN_ACCOUNT, SIGN_IN_ADDRESS, FailedAttempts
from libraryassembler.refusal import Refusal
from sqlalchemy import select

T0 = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
ACCOUNT = (SIGN_IN_ACCOUNT, "ana")
ADDRESS = (SIGN_IN_ADDRESS, "192.168.1.20")
GOOD = "correct horse battery staple"
BAD = "not the password at all"


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


@pytest.fixture
def session(db_session):
    return db_session


# --- the delay ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("failures, seconds", [
    (0, 0), (1, 0), (4, 0), (5, 1), (6, 2), (7, 4), (8, 8), (9, 16), (10, 32), (11, 64), (12, 128), (13, 256),
    (14, 512), (15, 900), (16, 900), (40, 900),
])
def test_after_5_failures_the_delay_starts_at_1_second_and_doubles_to_15_minutes(failures, seconds):
    assert throttle.delay(failures) == seconds


def test_four_failures_cost_nothing_and_the_fifth_starts_the_delay(session):
    for _ in range(4):
        throttle.fail(session, [ACCOUNT], at(0))
        throttle.guard(session, [ACCOUNT], at(0))

    throttle.fail(session, [ACCOUNT], at(0))

    with pytest.raises(Refusal) as refused:
        throttle.guard(session, [ACCOUNT], at(0))
    assert refused.value.code == "attempts_slowed"
    assert refused.value.details == {"retry_after": 1}
    assert refused.value.detail == "Too many failed attempts. Try again in 1 second."
    assert refused.value.status == 429
    throttle.guard(session, [ACCOUNT], at(1))


def test_each_failure_after_that_doubles_the_wait(session):
    clock = 0.0
    for failures in range(1, 12):
        throttle.fail(session, [ACCOUNT], at(clock))
        expected = throttle.delay(failures)
        assert throttle.wait(session, ACCOUNT, at(clock)) == expected
        clock += expected  # the next attempt comes the moment the delay is over


def test_the_wait_is_capped_at_15_minutes(session):
    for _ in range(40):
        throttle.fail(session, [ACCOUNT], at(0))

    assert throttle.wait(session, ACCOUNT, at(0)) == 900
    with pytest.raises(Refusal, match="15 minutes"):
        throttle.guard(session, [ACCOUNT], at(0))
    throttle.guard(session, [ACCOUNT], at(900))


def test_the_wait_counts_down_in_whole_seconds_rounded_up(session):
    for _ in range(6):
        throttle.fail(session, [ACCOUNT], at(0))  # 2 seconds

    assert throttle.wait(session, ACCOUNT, at(0.4)) == 2
    assert throttle.wait(session, ACCOUNT, at(1.0)) == 1
    assert throttle.wait(session, ACCOUNT, at(1.01)) == 1
    assert throttle.wait(session, ACCOUNT, at(2.0)) == 0


def test_an_attempt_made_during_a_delay_is_refused_and_does_not_count(session):
    for _ in range(5):
        throttle.fail(session, [ACCOUNT], at(0))

    for _ in range(10):
        with pytest.raises(Refusal):
            throttle.guard(session, [ACCOUNT], at(0.5))

    assert session.scalars(select(FailedAttempts.failures)).one() == 5


# --- per account and per address ---------------------------------------------------------------------------------


def test_the_account_and_the_address_are_counted_apart(session):
    for _ in range(5):
        throttle.fail(session, [ACCOUNT], at(0))

    throttle.guard(session, [ADDRESS], at(0))
    with pytest.raises(Refusal):
        throttle.guard(session, [ACCOUNT], at(0))
    with pytest.raises(Refusal):
        throttle.guard(session, [ADDRESS, ACCOUNT], at(0))


def test_one_address_trying_several_accounts_is_slowed_for_all_of_them(session):
    for name in ("ana", "bo", "cy", "di", "ed"):
        throttle.fail(session, [(SIGN_IN_ACCOUNT, name), ADDRESS], at(0))

    with pytest.raises(Refusal):
        throttle.guard(session, [(SIGN_IN_ACCOUNT, "fay"), ADDRESS], at(0))
    throttle.guard(session, [(SIGN_IN_ACCOUNT, "fay"), (SIGN_IN_ADDRESS, "192.168.1.21")], at(0))


def test_one_account_tried_from_several_addresses_is_slowed_for_all_of_them(session):
    for last in range(5):
        throttle.fail(session, [ACCOUNT, (SIGN_IN_ADDRESS, f"203.0.113.{last}")], at(0))

    with pytest.raises(Refusal):
        throttle.guard(session, [ACCOUNT, (SIGN_IN_ADDRESS, "203.0.113.99")], at(0))


def test_the_longer_of_the_two_waits_is_the_one_told(session):
    for _ in range(5):
        throttle.fail(session, [ADDRESS], at(0))
    for _ in range(8):
        throttle.fail(session, [ACCOUNT], at(0))

    with pytest.raises(Refusal) as refused:
        throttle.guard(session, [ADDRESS, ACCOUNT], at(0))

    assert refused.value.details == {"retry_after": 8}


def test_failed_api_keys_have_a_scope_of_their_own(session):
    for _ in range(5):
        throttle.fail(session, [(throttle.API_ADDRESS, "192.168.1.20")], at(0))

    throttle.guard(session, [ADDRESS], at(0))  # the same address can still sign in
    with pytest.raises(Refusal):
        throttle.guard(session, [(throttle.API_ADDRESS, "192.168.1.20")], at(0))


# --- forgetting ---------------------------------------------------------------------------------------------------


def test_a_count_is_forgotten_after_15_quiet_minutes_past_the_end_of_its_delay(session):
    for _ in range(7):
        throttle.fail(session, [ACCOUNT], at(0))  # 4 seconds

    throttle.fail(session, [ACCOUNT], at(4 + 14 * 60))
    assert session.scalars(select(FailedAttempts.failures)).one() == 8

    for _ in range(3):
        throttle.fail(session, [ACCOUNT], at(4 + 14 * 60))
    throttle.fail(session, [ACCOUNT], at(10_000))

    assert session.scalars(select(FailedAttempts.failures)).one() == 1
    assert throttle.wait(session, ACCOUNT, at(10_000)) == 0


def test_a_good_sign_in_clears_the_account_and_not_the_address(session):
    throttle.fail(session, [ACCOUNT, ADDRESS], at(0))

    throttle.clear(session, ACCOUNT)

    assert [row.scope for row in session.scalars(select(FailedAttempts))] == [SIGN_IN_ADDRESS]


def test_rows_older_than_a_day_are_dropped(session):
    throttle.fail(session, [ACCOUNT], at(0))
    throttle.fail(session, [ADDRESS], at(2 * 86400))

    assert [row.key for row in session.scalars(select(FailedAttempts))] == [ADDRESS[1]]


def test_a_very_long_name_is_counted_under_its_first_200_characters(session):
    throttle.fail(session, [(SIGN_IN_ACCOUNT, "x" * 5000)], at(0))

    assert session.scalars(select(FailedAttempts.key)).one() == "x" * 200
    assert throttle.wait(session, (SIGN_IN_ACCOUNT, "x" * 5000), at(0)) == 0


# --- the sign-in service ------------------------------------------------------------------------------------------


@pytest.fixture
def signed_up(ready_app, add_member):
    add_member(ready_app, "Ana", role="admin")
    return ready_app


def attempt(app, password: str, *, name: str = "Ana", address: str = "192.168.1.20", now: datetime = T0):
    with app.app_context(), session_scope(app) as session:
        try:
            return auth.sign_in(session, name, password, address=address, now=now)
        except Refusal as refusal:
            return refusal


def test_five_wrong_passwords_then_even_the_right_one_waits(signed_up):
    for _ in range(5):
        assert attempt(signed_up, BAD).code == "sign_in_refused"

    slowed = attempt(signed_up, GOOD)

    assert slowed.code == "attempts_slowed" and slowed.details == {"retry_after": 1}
    assert attempt(signed_up, GOOD, now=at(1)).id


def test_a_name_nobody_has_is_slowed_like_any_other(signed_up):
    for _ in range(5):
        assert attempt(signed_up, BAD, name="Nobody").code == "sign_in_refused"

    assert attempt(signed_up, BAD, name="Nobody").code == "attempts_slowed"


def test_the_account_is_slowed_whatever_case_the_name_is_typed_in(signed_up):
    for name in ("Ana", "ANA", "ana", "aNa", " Ana "):
        attempt(signed_up, BAD, name=name, address=f"203.0.113.{len(name)}{name.count('a')}")

    assert attempt(signed_up, GOOD, name="aNA", address="198.51.100.9").code == "attempts_slowed"


def test_a_good_sign_in_before_the_limit_clears_the_accounts_count(signed_up):
    for _ in range(4):
        attempt(signed_up, BAD, address="203.0.113.1")
    assert attempt(signed_up, GOOD, address="203.0.113.2").id

    for _ in range(4):
        assert attempt(signed_up, BAD, address="203.0.113.3").code == "sign_in_refused"
    assert attempt(signed_up, GOOD, address="203.0.113.4").id


def test_a_good_sign_in_does_not_wipe_the_slate_of_the_address(signed_up, add_member):
    add_member(signed_up, "Sam", role="member")
    for _ in range(4):
        attempt(signed_up, BAD, name="Sam", address="203.0.113.1")
    assert attempt(signed_up, GOOD, name="Ana", address="203.0.113.1").id

    attempt(signed_up, BAD, name="Sam", address="203.0.113.1")

    assert attempt(signed_up, GOOD, name="Ana", address="203.0.113.1").code == "attempts_slowed"


# --- over HTTP, across requests -----------------------------------------------------------------------------------


def post_sign_in(client, csrf_token, password: str, *, name: str = "Ana", **environ):
    token = csrf_token(client)
    return client.post("/sign-in", data={"csrf_token": token, "name": name, "password": password},
                       environ_overrides=environ)


def refusal_shown(client) -> str:
    return client.get("/sign-in").get_data(as_text=True)


def test_failures_are_kept_between_requests_and_the_sentence_says_how_long(signed_up, csrf_token):
    client = signed_up.test_client()

    for _ in range(5):
        post_sign_in(client, csrf_token, BAD)
    response = post_sign_in(client, csrf_token, GOOD)

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")
    assert "Too many failed attempts. Try again in" in refusal_shown(client)


def test_the_slowdown_survives_a_restart(signed_up, csrf_token, new_database_url):
    client = signed_up.test_client()
    for _ in range(5):
        post_sign_in(client, csrf_token, BAD)

    restarted = create_app(signed_up.config["APP_CONFIG"])
    fresh = restarted.test_client()
    post_sign_in(fresh, csrf_token, GOOD)

    assert "Too many failed attempts" in refusal_shown(fresh)


def test_a_slowed_client_cannot_sign_in_until_the_wait_is_over(signed_up, csrf_token, monkeypatch):
    clock = {"now": T0}
    monkeypatch.setattr(throttle, "_now", lambda: clock["now"])
    client = signed_up.test_client()
    for _ in range(5):
        post_sign_in(client, csrf_token, BAD)

    assert post_sign_in(client, csrf_token, GOOD).headers["Location"].startswith("/sign-in")
    clock["now"] += timedelta(seconds=2)

    assert post_sign_in(client, csrf_token, GOOD).headers["Location"] == "/"


# --- trusted proxies ------------------------------------------------------------------------------------------------


def rows(app) -> dict[tuple[str, str], int]:
    with app.app_context(), session_scope(app) as session:
        return {(row.scope, row.key): row.failures for row in session.scalars(select(FailedAttempts))}


@pytest.fixture
def behind_proxy(make_ready_app, add_member):
    app = make_ready_app("proxied", trusted_proxies=("10.0.0.5", "10.1.0.0/24"))
    add_member(app, "Ana", role="admin")
    return app


def test_a_forged_forwarded_header_from_an_unlisted_address_is_ignored(behind_proxy, csrf_token):
    client = behind_proxy.test_client()

    post_sign_in(client, csrf_token, BAD, REMOTE_ADDR="192.168.1.9", HTTP_X_FORWARDED_FOR="6.6.6.6")

    assert rows(behind_proxy)[(SIGN_IN_ADDRESS, "192.168.1.9")] == 1
    assert (SIGN_IN_ADDRESS, "6.6.6.6") not in rows(behind_proxy)


def test_a_forwarded_header_from_a_listed_proxy_is_used(behind_proxy, csrf_token):
    client = behind_proxy.test_client()

    post_sign_in(client, csrf_token, BAD, REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="203.0.113.7")

    assert rows(behind_proxy)[(SIGN_IN_ADDRESS, "203.0.113.7")] == 1
    assert (SIGN_IN_ADDRESS, "10.0.0.5") not in rows(behind_proxy)


def test_a_range_of_proxies_counts_too(behind_proxy, csrf_token):
    post_sign_in(behind_proxy.test_client(), csrf_token, BAD, REMOTE_ADDR="10.1.0.77",
                 HTTP_X_FORWARDED_FOR="203.0.113.8")

    assert (SIGN_IN_ADDRESS, "203.0.113.8") in rows(behind_proxy)


def test_two_clients_behind_one_proxy_are_slowed_separately(behind_proxy, csrf_token):
    noisy, quiet = behind_proxy.test_client(), behind_proxy.test_client()
    for _ in range(5):
        post_sign_in(noisy, csrf_token, BAD, name="Nobody", REMOTE_ADDR="10.0.0.5",
                     HTTP_X_FORWARDED_FOR="203.0.113.7")

    response = post_sign_in(quiet, csrf_token, GOOD, REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="203.0.113.50")

    assert response.headers["Location"] == "/"


def test_without_any_listed_proxy_the_header_is_never_believed(ready_app, add_member, csrf_token):
    add_member(ready_app, "Ana", role="admin")

    post_sign_in(ready_app.test_client(), csrf_token, BAD, REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="203.0.113.7")

    assert list(rows(ready_app)) == [(SIGN_IN_ACCOUNT, "ana"), (SIGN_IN_ADDRESS, "10.0.0.5")]


# --- reading the header -------------------------------------------------------------------------------------------


NETS = proxies.parse(["10.0.0.5", "10.1.0.0/24", "fd00::/8"])


@pytest.mark.parametrize("remote, header, expected", [
    ("192.168.1.9", None, "192.168.1.9"),
    ("192.168.1.9", "6.6.6.6", "192.168.1.9"),  # not a proxy: the header is a forgery
    ("10.0.0.5", None, "10.0.0.5"),  # a proxy that forwarded nobody
    ("10.0.0.5", "203.0.113.7", "203.0.113.7"),
    ("10.0.0.5", "6.6.6.6, 203.0.113.7", "203.0.113.7"),  # the client's own claim is to the left, and not believed
    ("10.0.0.5", "203.0.113.7, 10.1.0.9", "203.0.113.7"),  # a second proxy in the chain
    ("10.0.0.5", "10.1.0.9, 10.1.0.8", "10.0.0.5"),  # every entry is a proxy
    ("10.0.0.5", "203.0.113.7, not-an-address", "10.0.0.5"),  # garbage: none of it is believed
    ("10.0.0.5", "", "10.0.0.5"),
    ("10.0.0.5", "2001:db8::1", "2001:db8::1"),
    ("fd00::7", "2001:db8::2", "2001:db8::2"),
    ("::ffff:10.0.0.5", "203.0.113.7", "203.0.113.7"),  # an IPv4 proxy seen through an IPv6 socket
    ("10.0.0.5", "::ffff:203.0.113.7", "203.0.113.7"),
    ("10.0.0.6", "203.0.113.7", "10.0.0.6"),  # next to a proxy is not a proxy
])
def test_the_client_address_is_read_from_the_right_and_only_through_listed_proxies(remote, header, expected):
    assert proxies.client_address(remote, header, NETS) == expected


def test_no_address_at_all_is_counted_as_unknown_not_as_everybody():
    assert proxies.client_address(None, "1.2.3.4", NETS) == "unknown"
    assert proxies.client_address("", None, NETS) == "unknown"


def test_a_bad_entry_in_the_proxy_list_stops_startup_and_names_itself(tmp_path):
    with pytest.raises(ValueError, match="'10.0.0.999'.*not an IP address or a range"):
        AppConfig(database_url=f"sqlite:///{tmp_path / 'x.db'}", trusted_proxies=("10.0.0.5", "10.0.0.999"))


def test_the_proxy_list_is_empty_by_default_and_the_server_does_not_rewrite_addresses_itself():
    assert AppConfig().trusted_proxies == ()
    import inspect

    from libraryassembler import server

    assert "proxy_headers=False" in inspect.getsource(server.serve)


# --- failures that arrive together ------------------------------------------------------------------------------------


def test_failures_that_start_from_the_same_count_are_all_counted(ready_app):
    """Two wrong guesses handled at the same moment each read the count before either wrote it. Both must count (#258):
    the count goes up in the database, not from the number one request happened to read."""
    from libraryassembler.database import get_session_factory

    factory = get_session_factory(ready_app)
    first, second = factory(), factory()
    try:
        with ready_app.app_context():
            throttle.fail(first, [ACCOUNT], at(0))
            first.commit()
            seen = throttle._row(second, ACCOUNT)  # the second request has read the row, at one failure
            assert seen.failures == 1
            throttle.fail(first, [ACCOUNT], at(1))
            first.commit()
            throttle.fail(second, [ACCOUNT], at(1))
            second.commit()
            check = factory()
            try:
                counts = [row.failures for row in check.scalars(select(FailedAttempts))]
            finally:
                check.close()
        assert counts == [3]
    finally:
        first.close()
        second.close()
