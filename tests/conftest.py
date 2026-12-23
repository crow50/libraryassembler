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


def _config(database_url: str) -> AppConfig:
    return AppConfig(database_url=database_url, testing=True, sql_echo=False, secret_key="test-secret")


@pytest.fixture
def app(new_database_url):
    """Provides a Flask app with an initialized test database."""
    app = create_app(_config(new_database_url("test")))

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

    def _make(name: str = "isolated") -> Flask:
        app = create_app(_config(new_database_url(name)))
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
