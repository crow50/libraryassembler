"""First start: the setup code and the first admin (#85, spec 4.1 and section 5, ADR 0006).

The ticket's tests: with no admin a code is printed and not logged; a wrong or reused code is refused; after the first
admin exists the setup page is gone and no code is printed. Around them: no default account, the restore line, what
the first admin is, and that the console is the only place the code goes.
"""
from __future__ import annotations

import logging
import re

import pytest
from libraryassembler import AppConfig, asgi, create_app, server
from libraryassembler.database import get_engine, init_db, session_scope
from libraryassembler.members import Member, passwords, service, setup
from libraryassembler.provenance import history
from libraryassembler.refusal import Refusal
from sqlalchemy import select

PASSWORD = "correct horse battery staple"
# A password on the list, read from it so that none is spelled out here (Gitleaks flags a spelled-out one).
COMMON = min(entry for entry in passwords._common() if len(entry) >= passwords.MIN_LENGTH)
CODE_SHAPE = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}\b")


def code_in(text: str) -> str:
    found = CODE_SHAPE.findall(text)
    assert len(found) == 1, f"expected one setup code in {text!r}"
    return found[0]


def submit(client, csrf_token, *, code: str, name: str = "Ana", password: str = PASSWORD):
    token = csrf_token(client, "/setup")
    return client.post("/setup", data={"csrf_token": token, "code": code, "name": name, "password": password})


def members_of(app) -> list[Member]:
    with app.app_context(), session_scope(app) as session:
        return list(session.scalars(select(Member).order_by(Member.id)))


# --- the code ------------------------------------------------------------------------------------------------------


def test_with_no_admin_a_start_prints_a_setup_code_to_the_console(ready_app, capsys):
    code = setup.announce(ready_app, address="http://127.0.0.1:8000")

    printed = capsys.readouterr()
    assert code_in(printed.out) == code
    assert "http://127.0.0.1:8000/setup" in printed.out
    assert "never" not in printed.err and code not in printed.err


def test_the_code_is_not_in_the_log(ready_app, caplog, capsys):
    caplog.set_level(logging.DEBUG)

    code = setup.announce(ready_app)

    assert code not in caplog.text and code.replace("-", "") not in caplog.text
    assert code in capsys.readouterr().out


def test_the_setup_code_module_has_no_logging_in_it():
    import inspect

    source = inspect.getsource(setup)

    assert "import logging" not in source and "logger" not in source and "logging." not in source


def test_the_code_stays_out_of_the_log_while_it_is_used_and_refused(ready_app, csrf_token, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    code = setup.announce(ready_app)
    client = ready_app.test_client()

    submit(client, csrf_token, code="WRONG-WRONG-WRG1")
    submit(client, csrf_token, code=code)

    assert code not in caplog.text and code.replace("-", "") not in caplog.text


def test_each_start_prints_a_new_code_and_the_old_one_stops_working(ready_app, capsys):
    first = setup.announce(ready_app)
    second = setup.announce(ready_app)

    assert first != second
    assert not setup.state(ready_app).matches(first)
    assert setup.state(ready_app).matches(second)
    assert capsys.readouterr().out.count("Setup code:") == 2


def test_a_code_is_twelve_characters_of_an_alphabet_without_look_alikes():
    for _ in range(200):
        code = setup.new_code()
        assert CODE_SHAPE.fullmatch(code)
        assert not set(code) & set("ILOU")


def test_a_code_is_matched_however_it_is_typed(ready_app):
    code = setup.announce(ready_app, stream=open("/dev/null", "w"))
    typed = " " + code.lower().replace("-", " ").replace("1", "l").replace("0", "o") + " "

    assert setup.state(ready_app).matches(typed)
    assert not setup.state(ready_app).matches(code[:-1] + ("2" if code[-1] != "2" else "3"))


def test_a_start_that_cannot_read_the_database_says_so_and_prints_no_code(make_app, capsys):
    app = make_app("unmigrated")  # no init-db yet

    assert setup.announce(app) is None

    printed = capsys.readouterr()
    assert "init-db" in printed.err and not CODE_SHAPE.search(printed.out + printed.err)


# --- the setup page -------------------------------------------------------------------------------------------------


def test_the_setup_page_asks_for_the_code_a_name_and_a_password_and_points_at_the_restore_docs(ready_app):
    html = ready_app.test_client().get("/setup").get_data(as_text=True)

    assert 'name="code"' in html and 'name="name"' in html and 'name="password"' in html
    assert 'type="password"' in html
    assert "Restoring from a backup?" in html and "docs/restore.md" in html
    assert 'name="csrf_token"' in html


def test_the_restore_docs_the_page_points_to_exist(ready_app):
    from pathlib import Path

    import libraryassembler

    docs = Path(libraryassembler.__file__).resolve().parents[2] / "docs" / "restore.md"

    assert docs.is_file()


def test_with_no_admin_every_page_and_the_sign_in_form_lead_to_the_setup_page(ready_app):
    client = ready_app.test_client()

    assert client.get("/sign-in").headers["Location"] == "/setup"
    assert client.get("/").headers["Location"].startswith("/sign-in")
    assert client.get("/", follow_redirects=True).request.path == "/setup"


def test_there_is_no_default_account(ready_app, sign_in):
    assert members_of(ready_app) == []
    client = ready_app.test_client()

    for name, password in (("admin", "admin"), ("Admin", "password1234"), ("root", "correct horse battery staple")):
        response = sign_in(client, name, password)
        assert response.status_code == 303
        assert client.get("/").headers["Location"].startswith("/sign-in")


def test_a_wrong_code_is_refused_and_nothing_is_made(ready_app, csrf_token, capsys):
    setup.announce(ready_app)
    client = ready_app.test_client()

    response = submit(client, csrf_token, code="ABCD-EFGH-JKMN")

    assert response.status_code == 303 and response.headers["Location"] == "/setup#flash"
    page = client.get("/setup").get_data(as_text=True)
    assert "The setup code is not right, or it has been used." in page
    assert members_of(ready_app) == []


def test_asking_with_no_code_having_been_printed_is_refused_too(ready_app, csrf_token):
    client = ready_app.test_client()

    submit(client, csrf_token, code="ABCD-EFGH-JKMN")

    assert members_of(ready_app) == []


def test_a_wrong_code_does_not_use_up_the_right_one(ready_app, csrf_token, capsys):
    code = setup.announce(ready_app)
    client = ready_app.test_client()
    submit(client, csrf_token, code="ABCD-EFGH-JKMN")

    response = submit(client, csrf_token, code=code)

    assert response.status_code == 303 and response.headers["Location"] == "/#flash"
    assert [member.name for member in members_of(ready_app)] == ["Ana"]


def test_the_right_code_makes_the_first_admin_signed_in_and_on_the_home_page(ready_app, csrf_token, capsys):
    code = setup.announce(ready_app)
    client = ready_app.test_client()

    response = submit(client, csrf_token, code=code, name="Ana")

    assert response.status_code == 303 and response.headers["Location"] == "/#flash"
    home = client.get("/", follow_redirects=True).get_data(as_text=True)
    assert "Welcome, Ana. You are the admin of this library." in home
    assert 'href="/settings"' in home  # an admin: the Settings entry shows
    [ana] = members_of(ready_app)
    assert (ana.name, ana.role) == ("Ana", "admin") and ana.password_hash.startswith("$argon2id$")


def test_the_first_admin_is_recorded_as_acting_for_themselves(ready_app, csrf_token, capsys):
    code = setup.announce(ready_app)
    submit(ready_app.test_client(), csrf_token, code=code, name="Ana")

    with ready_app.app_context(), session_scope(ready_app) as session:
        [item] = history.activity_log(session).items

    assert (item.kind, item.by, item.through, item.outcome) == ("member_added", "Ana", "web", "succeeded")


def test_a_code_is_good_once(ready_app, capsys):
    code = setup.announce(ready_app)
    with ready_app.app_context(), session_scope(ready_app) as session:
        setup.create_first_admin(ready_app, session, code=code, name="Ana", password=PASSWORD)

        # Whatever happens to the admin afterwards, the code that made them is gone.
        session.execute(Member.__table__.delete())
        with pytest.raises(Refusal) as refused:
            setup.create_first_admin(ready_app, session, code=code, name="Bo", password=PASSWORD)

    assert refused.value.code == "setup_code_invalid"


def test_two_requests_with_the_same_code_make_one_admin(ready_app, monkeypatch, capsys):
    code = setup.announce(ready_app)
    with ready_app.app_context(), session_scope(ready_app) as session:
        setup.create_first_admin(ready_app, session, code=code, name="Ana", password=PASSWORD)
        monkeypatch.setattr(setup, "is_open", lambda s: True)  # the second request saw no admin yet

        with pytest.raises(Refusal) as refused:
            setup.create_first_admin(ready_app, session, code=code, name="Bo", password=PASSWORD)
        assert refused.value.code == "setup_code_invalid"
    assert [member.name for member in members_of(ready_app)] == ["Ana"]


def test_a_password_that_will_not_do_is_refused_and_does_not_cost_the_code(ready_app, csrf_token, capsys):
    code = setup.announce(ready_app)
    client = ready_app.test_client()

    assert submit(client, csrf_token, code=code, password="too short").status_code == 303
    assert "needs at least 12 characters" in client.get("/setup").get_data(as_text=True)
    assert submit(client, csrf_token, code=code, password=COMMON).status_code == 303
    assert "list of common passwords" in client.get("/setup").get_data(as_text=True)
    assert members_of(ready_app) == []

    assert submit(client, csrf_token, code=code).headers["Location"] == "/#flash"
    assert len(members_of(ready_app)) == 1


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_a_name_that_will_not_do_is_refused_and_does_not_cost_the_code(ready_app, csrf_token, capsys, name):
    code = setup.announce(ready_app)
    client = ready_app.test_client()

    submit(client, csrf_token, code=code, name=name)

    assert members_of(ready_app) == []
    assert setup.state(ready_app).matches(code)


def test_a_refusal_on_the_setup_page_is_shown_after_the_redirect(ready_app, csrf_token, capsys):
    setup.announce(ready_app)
    client = ready_app.test_client()
    token = csrf_token(client, "/setup")

    response = client.post("/setup", data={"csrf_token": token, "code": "ABCD-EFGH-JKMN", "name": "Ana",
                                           "password": PASSWORD}, follow_redirects=True)

    html = response.get_data(as_text=True)
    assert response.request.path == "/setup"
    assert 'role="alert"' in html and "The setup code is not right, or it has been used." in html


def test_the_setup_form_needs_its_form_token(ready_app, capsys):
    code = setup.announce(ready_app)

    response = ready_app.test_client().post("/setup", data={"code": code, "name": "Ana", "password": PASSWORD})

    assert response.status_code == 400
    assert members_of(ready_app) == []


# --- once there is an admin -------------------------------------------------------------------------------------------


@pytest.fixture
def with_admin(ready_app, add_member):
    add_member(ready_app, "Ana", role="admin")
    return ready_app


def test_after_the_first_admin_exists_the_setup_page_is_gone(with_admin, csrf_token):
    client = with_admin.test_client()

    assert client.get("/setup").status_code == 404
    token = csrf_token(client)
    assert client.post("/setup", data={"csrf_token": token, "code": "ABCD-EFGH-JKMN", "name": "Eve",
                                       "password": PASSWORD}).status_code == 404
    assert [member.name for member in members_of(with_admin)] == ["Ana"]


def test_after_the_first_admin_exists_no_code_is_printed(with_admin, capsys):
    assert setup.announce(with_admin) is None

    printed = capsys.readouterr()
    assert printed.out == "" and printed.err == ""
    assert not setup.state(with_admin).issued


def test_an_admin_appearing_withdraws_a_code_that_was_printed(ready_app, add_member, capsys):
    code = setup.announce(ready_app)
    add_member(ready_app, "Ana", role="admin")

    assert setup.announce(ready_app) is None
    assert not setup.state(ready_app).matches(code)


def test_a_start_after_the_admin_exists_shows_the_sign_in_page_and_nothing_about_setup(with_admin):
    html = with_admin.test_client().get("/sign-in").get_data(as_text=True)

    assert "Sign in" in html and "First start" not in html


def test_the_first_admin_service_refuses_once_there_is_an_admin(with_admin):
    with with_admin.app_context(), session_scope(with_admin) as session:
        with pytest.raises(Refusal) as refused:
            service.add_first_admin(session, name="Eve", password_hash="x")

    assert refused.value.code == "setup_closed"


# --- at server start ----------------------------------------------------------------------------------------------


def test_only_starting_the_server_prints_the_code(tmp_path, capsys, monkeypatch):
    config = AppConfig(database_url=f"sqlite:///{tmp_path / 'start.db'}", testing=True, secret_key="x",
                       host="127.0.0.1", port=8123)
    app = create_app(config)
    with app.app_context():
        init_db()
    get_engine(app).dispose()

    asgi.create_asgi_app(config)
    assert capsys.readouterr().out == ""

    started = {}
    monkeypatch.setattr(server.uvicorn, "run", lambda application, **kwargs: started.update(kwargs))
    server.serve(config)

    out = capsys.readouterr().out
    assert code_in(out) and "http://127.0.0.1:8123/setup" in out
    assert started["workers"] == 1
