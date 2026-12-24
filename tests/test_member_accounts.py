"""Resets, password changes and removing a member (#88, spec 4.1).

The ticket's tests: after each of the three, the member's existing sessions are refused; the command-line reset works
with no admin signed in. Around them: each is recorded in History, the password rules apply, only admins reset or
remove, and the Members page an admin does it from.
"""
from __future__ import annotations

import pytest
from click.testing import CliRunner
from libraryassembler import cli as cli_module
from libraryassembler.database import session_scope
from libraryassembler.members import Acting, Member, passwords, service
from libraryassembler.provenance import Entity, history
from libraryassembler.refusal import Refusal
from sqlalchemy import select

OLD = "correct horse battery staple"
NEW = "a brand new longer passphrase"
COMMON = min(entry for entry in passwords._common() if len(entry) >= passwords.MIN_LENGTH)


@pytest.fixture
def household(ready_app, add_member, sign_in):
    """Ana, an admin, and Sam, a member, each signed in on their own browser."""
    ids = {"Ana": add_member(ready_app, "Ana", role="admin"), "Sam": add_member(ready_app, "Sam", role="member")}
    clients = {}
    for name in ids:
        clients[name] = ready_app.test_client()
        assert sign_in(clients[name], name).status_code == 303
    return ready_app, ids, clients


def signed_in(client) -> bool:
    return client.get("/").status_code == 200


def post(client, csrf_token, path: str, page: str = "/", **data):
    return client.post(path, data={"csrf_token": csrf_token(client, page), **data})


def acting_as(app, name: str) -> Acting:
    with app.app_context(), session_scope(app) as session:
        return Acting.of(service.find(session, name))


def log(app) -> list[tuple[str, str, str]]:
    with app.app_context(), session_scope(app) as session:
        return [(item.kind, item.by, item.through) for item in reversed(history.activity_log(session).items)]


# --- an admin resets a password ----------------------------------------------------------------------------------


def test_after_an_admin_resets_a_password_the_members_sessions_are_refused(household, csrf_token):
    app, ids, clients = household
    second_browser = app.test_client()
    second_browser.post("/sign-in", data={"csrf_token": csrf_token(second_browser), "name": "Sam", "password": OLD})
    assert signed_in(clients["Sam"]) and signed_in(second_browser)

    response = post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/password", "/settings/members",
                    password=NEW)

    assert response.status_code == 303 and response.headers["Location"] == "/settings/members#flash"
    assert not signed_in(clients["Sam"]) and not signed_in(second_browser)
    assert signed_in(clients["Ana"])


def test_the_new_password_signs_in_and_the_old_one_does_not(household, csrf_token, sign_in):
    app, ids, clients = household
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/password", "/settings/members", password=NEW)

    old_way, new_way = app.test_client(), app.test_client()
    sign_in(old_way, "Sam", OLD)
    assert not signed_in(old_way)
    assert sign_in(new_way, "Sam", NEW).headers["Location"] == "/" and signed_in(new_way)


def test_a_reset_has_to_pass_the_password_rules_and_changes_nothing_when_it_does_not(household, csrf_token):
    app, ids, clients = household

    for bad, sentence in (("short", "needs at least 12 characters"), (COMMON, "list of common passwords")):
        post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/password", "/settings/members",
             password=bad)
        page = clients["Ana"].get("/settings/members").get_data(as_text=True)
        assert sentence in page and 'role="alert"' in page

    assert signed_in(clients["Sam"])
    with app.app_context(), session_scope(app) as session:
        assert session.get(Member, ids["Sam"]).session_counter == 0


def test_a_reset_of_an_admins_own_password_keeps_that_browser_signed_in(household, csrf_token, sign_in):
    app, ids, clients = household

    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Ana']}/password", "/settings/members", password=NEW)

    assert signed_in(clients["Ana"])
    other = app.test_client()
    assert sign_in(other, "Ana", NEW).headers["Location"] == "/"


def test_a_plain_member_cannot_reset_anyones_password_or_open_the_page(household, csrf_token):
    app, ids, clients = household

    page = clients["Sam"].get("/settings/members")
    response = post(clients["Sam"], csrf_token, f"/settings/members/{ids['Ana']}/password", password=NEW)

    assert page.status_code == 403 and "Only an admin may change members." in page.get_data(as_text=True)
    assert response.status_code == 403
    assert clients["Sam"].get("/settings").status_code == 403


# --- a member changes their own password -------------------------------------------------------------------------


def test_after_a_password_change_the_members_other_sessions_are_refused(household, csrf_token):
    app, ids, clients = household
    other = app.test_client()
    other.post("/sign-in", data={"csrf_token": csrf_token(other), "name": "Sam", "password": OLD})
    assert signed_in(other)

    with app.app_context(), session_scope(app) as session:
        service.change_password(session, acting_as(app, "Sam"), OLD, NEW)

    assert not signed_in(other) and not signed_in(clients["Sam"])


def test_a_member_who_changes_their_password_keeps_the_session_that_did_it():
    from flask import Flask, g, session as cookie
    from libraryassembler.members import sessions, web

    app = Flask(__name__)
    app.secret_key = "x"
    member = Member(id=4, name="Sam", name_key="sam", role="member", password_hash="x", session_counter=3,
                    created_at=sessions._now())
    with app.test_request_context("/"):
        g.member = member
        sessions.start(member, remember=False)
        member.session_counter += 1

        web.keep_signed_in(member)

        assert cookie["member"]["counter"] == 4


def test_the_wrong_current_password_is_refused_and_counted_as_a_failed_sign_in(household):
    app, ids, clients = household

    with app.app_context(), session_scope(app) as session:
        acting = acting_as(app, "Sam")
        for _ in range(5):
            with pytest.raises(Refusal) as refused:
                service.change_password(session, acting, "not my password", NEW)
            assert refused.value.code == "password_current_wrong"
        with pytest.raises(Refusal) as slowed:
            service.change_password(session, acting, OLD, NEW)

    assert slowed.value.code == "attempts_slowed"


def test_a_new_password_that_is_too_common_changes_nothing(household):
    app, ids, clients = household

    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal) as refused:
            service.change_password(session, acting_as(app, "Sam"), OLD, COMMON)
        assert refused.value.code == "password_too_common"
        assert session.get(Member, ids["Sam"]).session_counter == 0
    assert signed_in(clients["Sam"])


def test_only_a_signed_in_member_changes_their_own_password(household):
    app, ids, clients = household
    with app.app_context(), session_scope(app) as session:
        with pytest.raises(ValueError):
            service.change_password(session, Acting.command_line(), OLD, NEW)


# --- removing a member --------------------------------------------------------------------------------------------


def test_after_a_member_is_removed_their_sessions_are_refused(household, csrf_token):
    app, ids, clients = household

    response = post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/remove", "/settings/members")

    assert response.status_code == 303
    assert not signed_in(clients["Sam"])
    assert "Sam is removed. They stay in History as a name." in clients["Ana"].get("/settings/members") \
        .get_data(as_text=True)


def test_removal_asks_first_and_says_what_it_does(household):
    app, ids, clients = household

    page = clients["Ana"].get(f"/settings/members/{ids['Sam']}/remove").get_data(as_text=True)

    form = page.split("<main")[1]
    assert "Remove Sam?" in form and "stays in History" in form
    assert form.count("<form") == form.count('name="csrf_token"') == 1
    assert signed_in(clients["Sam"])  # looking at the question changed nothing


def test_the_last_admin_cannot_be_removed_from_the_page(household, csrf_token):
    app, ids, clients = household

    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Ana']}/remove", "/settings/members")

    assert "Ana is the last admin and cannot be removed." in clients["Ana"].get("/settings/members") \
        .get_data(as_text=True)
    assert signed_in(clients["Ana"])


def test_a_removed_member_cannot_sign_in_again_and_their_name_stays_in_history(household, csrf_token, sign_in):
    app, ids, clients = household
    post(clients["Sam"], csrf_token, "/sign-out")
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/remove", "/settings/members")

    again = app.test_client()
    assert sign_in(again, "Sam").status_code == 303
    assert not signed_in(again)
    with app.app_context(), session_scope(app) as session:
        assert [item.by for item in history.member_history(session, ids["Sam"]).items][:1] == ["Ana"]


# --- recorded in History ---------------------------------------------------------------------------------------


def test_each_of_the_three_is_recorded_in_history_with_who_and_how(household, csrf_token):
    app, ids, clients = household
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/password", "/settings/members", password=NEW)
    with app.app_context(), session_scope(app) as session:
        service.change_password(session, acting_as(app, "Sam"), NEW, OLD)
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/remove", "/settings/members")

    kinds = [entry for entry in log(app) if entry[0].startswith(("password", "member_removed"))]

    assert kinds == [("password_reset", "Ana", "web"), ("password_changed", "Sam (removed)", "web"),
                     ("member_removed", "Ana", "web")]


def test_what_the_password_was_is_never_recorded(household, csrf_token):
    app, ids, clients = household
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/password", "/settings/members", password=NEW)

    with app.app_context(), session_scope(app) as session:
        recorded = " ".join(str(entity.attributes) for entity in session.scalars(select(Entity)))
        recorded += " ".join(str(item) for item in history.activity_log(session).items)

    assert NEW not in recorded and OLD not in recorded and "argon2" not in recorded


def test_a_reset_is_in_the_history_of_the_member_it_was_done_to(household, csrf_token):
    app, ids, clients = household
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/password", "/settings/members", password=NEW)

    with app.app_context(), session_scope(app) as session:
        items = history.member_history(session, ids["Sam"]).items

    assert [(item.kind, item.by) for item in items] == [("password_reset", "Ana"), ("member_added", "cli")]


# --- the command line --------------------------------------------------------------------------------------------


@pytest.fixture
def command_line(tmp_path, monkeypatch):
    """The command, run against a database in a data directory, as an operator would run it."""
    from libraryassembler import AppConfig, create_app
    from libraryassembler.database import get_engine, init_db

    url = f"sqlite:///{tmp_path / 'cli.db'}"
    app = create_app(AppConfig(database_url=url, testing=True, secret_key="x"))
    app.config["PASSWORD_HASH_PARAMS"] = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
    with app.app_context():
        init_db()
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(cli_module, "create_app", lambda config=None: _cli_app(url))

    def _cli_app(database_url):
        built = create_app(AppConfig(database_url=database_url, testing=True, secret_key="x"))
        built.config["PASSWORD_HASH_PARAMS"] = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
        return built

    with app.app_context(), session_scope(app) as session:
        service.create_member(session, Acting.command_line(), name="Ana", role="admin",
                              password_hash=passwords.hash_password(OLD))
    yield app, url
    get_engine(app).dispose()


def run_reset(name: str, *lines: str):
    return CliRunner().invoke(cli_module.cli, ["reset-password", name], input="\n".join(lines) + "\n")


def test_the_command_line_resets_a_sole_admins_password_with_nobody_signed_in(command_line):
    app, url = command_line

    result = run_reset("Ana", NEW, NEW)

    assert result.exit_code == 0, result.output
    assert "Ana's password is reset and they are signed out everywhere." in result.output
    assert NEW not in result.output  # not echoed back
    with app.app_context(), session_scope(app) as session:
        ana = service.find(session, "Ana")
        assert passwords.verify(ana.password_hash, NEW) and not passwords.verify(ana.password_hash, OLD)
        assert ana.session_counter == 1


def test_the_command_line_reset_is_recorded_as_done_at_the_command_line(command_line):
    app, url = command_line
    run_reset("Ana", NEW, NEW)

    with app.app_context(), session_scope(app) as session:
        newest = history.activity_log(session).items[0]

    assert (newest.kind, newest.by, newest.through) == ("password_reset", "cli", "cli")


def test_the_command_line_names_a_member_that_is_not_there(command_line):
    result = run_reset("Nobody", NEW, NEW)

    assert result.exit_code == 1 and "There is no member called “Nobody”." in result.output


def test_the_command_line_refuses_a_password_that_will_not_do_with_the_reason(command_line):
    app, url = command_line

    for bad, sentence in (("short", "at least 12 characters"), (COMMON, "common passwords")):
        result = run_reset("Ana", bad, bad)
        assert result.exit_code == 1 and sentence in result.output

    with app.app_context(), session_scope(app) as session:
        assert passwords.verify(service.find(session, "Ana").password_hash, OLD)


def test_the_command_line_asks_twice_and_stops_when_the_two_differ(command_line):
    app, url = command_line

    again = NEW + " again"
    result = run_reset("Ana", NEW, "something else", again, again)

    assert "do not match" in result.output
    with app.app_context(), session_scope(app) as session:
        assert passwords.verify(service.find(session, "Ana").password_hash, again)


def test_the_command_is_listed_in_the_help():
    result = CliRunner().invoke(cli_module.cli, ["--help"])

    assert "reset-password" in result.output


# --- the Members page ------------------------------------------------------------------------------------------


def test_the_settings_link_in_the_menu_leads_to_a_page_for_admins(household):
    app, ids, clients = household

    assert 'href="/settings"' in clients["Ana"].get("/").get_data(as_text=True)
    assert 'href="/settings"' not in clients["Sam"].get("/").get_data(as_text=True)
    assert 'href="/settings/members"' in clients["Ana"].get("/settings").get_data(as_text=True)


def test_the_members_page_lists_everyone_with_a_plain_form_for_each_action(household):
    app, ids, clients = household

    html = clients["Ana"].get("/settings/members").get_data(as_text=True)

    assert "Ana (you)" in html and ">Sam<" in html
    assert html.count("<form") == html.count('name="csrf_token"') >= 5
    assert html.count("<script") == 1  # only the vendored htmx, which enhances nothing here: it works without


def test_an_admin_adds_a_member_who_can_then_sign_in(household, csrf_token, sign_in):
    app, ids, clients = household

    post(clients["Ana"], csrf_token, "/settings/members", "/settings/members", name="Bo", role="member",
         password="bo has a long password")

    assert "Bo is now a member." in clients["Ana"].get("/settings/members").get_data(as_text=True)
    assert sign_in(app.test_client(), "Bo", "bo has a long password").headers["Location"] == "/"
    assert ("member_added", "Ana", "web") in log(app)


def test_adding_a_member_with_a_name_in_use_or_a_weak_password_is_refused_with_the_reason(household, csrf_token):
    app, ids, clients = household

    post(clients["Ana"], csrf_token, "/settings/members", "/settings/members", name="sam", role="member",
         password="bo has a long password")
    assert "There is already a member called “sam”." in clients["Ana"].get("/settings/members").get_data(as_text=True)
    post(clients["Ana"], csrf_token, "/settings/members", "/settings/members", name="Bo", role="member",
         password="short")
    assert "needs at least 12 characters" in clients["Ana"].get("/settings/members").get_data(as_text=True)
    with app.app_context(), session_scope(app) as session:
        assert [member.name for member in service.members(session)] == ["Ana", "Sam"]


def test_an_admin_makes_a_member_an_admin_and_the_last_admin_cannot_step_down(household, csrf_token):
    app, ids, clients = household

    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Ana']}/role", "/settings/members", role="member")
    assert "Ana is the last admin and cannot be demoted." in clients["Ana"].get("/settings/members") \
        .get_data(as_text=True)
    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/role", "/settings/members", role="admin")
    assert "Sam is now an admin." in clients["Ana"].get("/settings/members").get_data(as_text=True)
    assert 'href="/settings"' in clients["Sam"].get("/").get_data(as_text=True)


def test_a_role_that_does_not_exist_is_refused(household, csrf_token):
    app, ids, clients = household

    post(clients["Ana"], csrf_token, f"/settings/members/{ids['Sam']}/role", "/settings/members", role="owner")

    assert "That role does not exist." in clients["Ana"].get("/settings/members").get_data(as_text=True)


def test_a_member_that_is_not_there_is_not_found(household, csrf_token):
    app, ids, clients = household

    assert clients["Ana"].get("/settings/members/999/remove").status_code == 404
    assert post(clients["Ana"], csrf_token, "/settings/members/999/remove", "/settings/members").status_code == 404


def test_every_post_on_the_members_page_needs_the_form_token(household):
    app, ids, clients = household

    for path in ("/settings/members", f"/settings/members/{ids['Sam']}/role",
                 f"/settings/members/{ids['Sam']}/password", f"/settings/members/{ids['Sam']}/remove"):
        assert clients["Ana"].post(path, data={"role": "admin", "password": NEW}).status_code == 400
    assert signed_in(clients["Sam"])
