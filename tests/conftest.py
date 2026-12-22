from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from typing import Callable

import pytest
from flask import Flask
from libraryassembler import AppConfig, create_app
from libraryassembler.database import get_engine, init_db
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

# Ensure the src directory is importable when the package is not installed.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

# The suite runs on SQLite unless CI points it at a server (ADR 0004: portable by construction, tested on both).
# This is a test-only variable, never the application's DATABASE_URL, so a run can not touch a household's data.
# The URL names a server and a role that may create databases; every test gets a database of its own on it.
TEST_DATABASE_URL = os.getenv("LIBRARYASSEMBLER_TEST_DATABASE_URL") or None
# CI says which engine a run is meant to use, so a run that quietly fell back to SQLite fails (see test_portability).
EXPECTED_DATABASE = os.getenv("LIBRARYASSEMBLER_EXPECT_DATABASE") or None


def _server_backend() -> str:
    return make_url(TEST_DATABASE_URL).get_backend_name() if TEST_DATABASE_URL else "sqlite"


def pytest_report_header(config) -> str:
    if not TEST_DATABASE_URL:
        return "database: sqlite (a file per test)"
    url = make_url(TEST_DATABASE_URL)
    return f"database: {url.get_backend_name()} at {url.host}:{url.port} (a database per test)"


@pytest.fixture
def new_database_url(tmp_path) -> Callable[[str], str]:
    """Return a function that makes an empty database for the test and gives its URL.

    On SQLite that is a file in the test's temporary folder. On a server it is a freshly created database that is
    dropped when the test ends, so tests can not see each other's tables.
    """
    created: list[str] = []

    def _new(name: str = "test") -> str:
        if not TEST_DATABASE_URL:
            return f"sqlite:///{tmp_path / (name + '.db')}"
        database = f"la_test_{uuid.uuid4().hex[:16]}"
        admin = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
        try:
            with admin.connect() as connection:
                connection.execute(text(f'CREATE DATABASE "{database}"'))
        finally:
            admin.dispose()
        created.append(database)
        return make_url(TEST_DATABASE_URL).set(database=database).render_as_string(hide_password=False)

    yield _new

    if created:
        admin = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
        try:
            with admin.connect() as connection:
                for database in created:
                    connection.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        finally:
            admin.dispose()


@pytest.fixture(scope="session")
def expected_database() -> str:
    """The engine this run is meant to use: what CI asked for, else what the test database URL points at."""
    return EXPECTED_DATABASE or _server_backend()


#: The cheapest argon2id the library accepts, so a suite that makes hundreds of members stays fast. What a household
#: runs is the library's own default; ``test_passwords`` checks that one.
FAST_HASHING = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}


def _config(database_url: str, **overrides) -> AppConfig:
    return AppConfig(database_url=database_url, testing=True, sql_echo=False, secret_key="test-secret", **overrides)


@pytest.fixture
def app(new_database_url):
    """Provides a Flask app with an initialized test database."""
    app = create_app(_config(new_database_url("test")))
    app.config["PASSWORD_HASH_PARAMS"] = FAST_HASHING

    with app.app_context():
        init_db()
        yield app
    get_engine(app).dispose()


@pytest.fixture
def make_app(new_database_url):
    """Build apps with their own database and no application context left open.

    The ``app`` fixture keeps a context pushed for the whole test, which stops
    Flask from running request-end teardown for test-client requests. Tests of
    request-scoped behaviour use this factory instead.
    """
    built: list[Flask] = []

    def _make(name: str = "isolated", **overrides) -> Flask:
        app = create_app(_config(new_database_url(name), **overrides))
        app.config["PASSWORD_HASH_PARAMS"] = FAST_HASHING
        built.append(app)
        return app

    yield _make

    for app in built:
        get_engine(app).dispose()


@pytest.fixture
def db_session(make_app):
    """A session on a migrated database, for tests of services that take the session they work in."""
    from libraryassembler.database import get_session_factory

    app = make_app("service")
    with app.app_context():
        init_db()
    session = get_session_factory(app)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def client(app):
    """Provides a Flask test client."""
    return app.test_client()


@pytest.fixture
def runner(app):
    """Provides a Flask test CLI runner."""
    return app.test_cli_runner()


# --- members and signing in ---------------------------------------------------------------------------------------

PASSWORD = "correct horse battery staple"


@pytest.fixture
def make_ready_app(make_app):
    """Build apps on a migrated database, with any configuration: ``make_ready_app(trusted_proxies=("10.0.0.5",))``."""

    def _make(name: str = "ready", **overrides) -> Flask:
        app = make_app(name, **overrides)
        with app.app_context():
            init_db()
        return app

    return _make


@pytest.fixture
def ready_app(make_ready_app):
    """An app on a migrated database with no application context left open, as a running server has."""
    return make_ready_app()


@pytest.fixture
def add_member():
    """Add a member the way the command line does, and commit. ``add_member(app, "Sam", role="member")``."""
    from libraryassembler.database import session_scope
    from libraryassembler.members import Acting, Role, passwords, service

    def _add(app, name: str = "Ana", *, role: str = "admin", password: str = PASSWORD):
        with app.app_context(), session_scope(app) as session:
            with app.test_request_context():
                password_hash = passwords.hash_password(password)
            member = service.create_member(session, Acting.command_line(), name=name, role=Role(role),
                                           password_hash=password_hash)
            session.flush()
            return member.id

    return _add


@pytest.fixture
def csrf_token():
    """The form token the server hands this browser: read from a page that has a form. ``csrf_token(client)``."""
    import re

    def _token(client, path: str = "/sign-in") -> str:
        html = client.get(path, follow_redirects=True).get_data(as_text=True)
        match = re.search(r'name="csrf_token" value="([^"]+)"', html)
        assert match, f"{path} has no form with a token"
        return match.group(1)

    return _token


@pytest.fixture
def sign_in(csrf_token):
    """Sign a test client in through the real form. ``sign_in(client, "Ana", remember=True)``."""

    def _sign_in(client, name: str = "Ana", password: str = PASSWORD, *, remember: bool = False, **headers):
        data = {"csrf_token": csrf_token(client), "name": name, "password": password}
        if remember:
            data["remember"] = "on"
        return client.post("/sign-in", data=data, headers=headers)

    return _sign_in


@pytest.fixture
def signed_in_client(ready_app, add_member, sign_in):
    """A test client signed in as Ana, an admin."""
    add_member(ready_app, "Ana", role="admin")
    client = ready_app.test_client()
    assert sign_in(client).status_code == 303
    return client


@pytest.fixture
def open_routes():
    """Let anybody call the throwaway routes a test adds to an app, as if signing in and the form token did not exist.

    Everything not public is closed to the signed-out, and every form needs its token, so a test that adds a route
    to see what the layout, the database or the problem details do with it calls this once the routes are defined.
    Tests of signing in and of the token do not use it.
    """
    from libraryassembler.members import sessions

    def _open(app: Flask) -> Flask:
        for endpoint, view in list(app.view_functions.items()):
            # Only the test's own routes: the library's views are shared by every app, and marking one would leak.
            if endpoint == "static" or sessions.is_public(view) or view.__module__.startswith("libraryassembler"):
                continue
            view.public = True
            view.token_exempt = True
        return app

    return _open
