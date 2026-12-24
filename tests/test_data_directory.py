"""The data directory is owner-only, warns when it is not, and holds a lasting session key (#118, ADR 0006, spec 4.2).

The ticket's tests: new files are owner-only; a world-readable file triggers the warning; a session survives a restart.
"""
from __future__ import annotations

import logging
import os
import stat

import pytest
from libraryassembler import AppConfig, create_app, server
from libraryassembler import datadir
from libraryassembler.config import ConfigError
from libraryassembler.database import get_engine, init_db

PASSWORD = "correct horse battery staple"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in ("SECRET_KEY", "DATABASE_URL", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "data"
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(path))
    return path


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def started(home):
    """A data directory as a first start leaves it: the configuration read, the app built, the database made."""
    config = AppConfig.load()
    app = create_app(config)
    with app.app_context():
        init_db()
    yield home
    get_engine(app).dispose()


# --- owner-only ---------------------------------------------------------------------------------------------------


def test_everything_a_first_start_makes_is_for_its_owner_alone(started):
    assert mode(started) == 0o700
    for name in ("config.toml", "session.key", "libraryassembler.db"):
        assert mode(started / name) == 0o600, name


def test_a_strict_umask_cannot_make_them_looser_and_a_loose_one_does_not_either(home):
    previous = os.umask(0o000)
    try:
        config = AppConfig.load()
        app = create_app(config)
        with app.app_context():
            init_db()
    finally:
        os.umask(previous)

    for path in (home, home / "config.toml", home / "session.key", home / "libraryassembler.db"):
        assert mode(path) & 0o077 == 0, path
    get_engine(app).dispose()


def test_there_is_no_moment_when_a_new_file_is_readable_by_others(tmp_path):
    path = tmp_path / "secret.txt"
    previous = os.umask(0o000)
    try:
        assert datadir.write_new_file(path, "x") is True
        assert mode(path) == 0o600
        assert datadir.write_new_file(path, "y") is False  # never overwritten
    finally:
        os.umask(previous)

    assert path.read_text() == "x"


def test_files_that_were_already_there_are_not_changed_by_a_start(home):
    home.mkdir(mode=0o755)
    home.chmod(0o755)
    (home / "config.toml").write_text("port = 8123\n")
    (home / "config.toml").chmod(0o644)

    AppConfig.load()

    assert mode(home) == 0o755 and mode(home / "config.toml") == 0o644  # the warning says; the household decides


# --- the warning ----------------------------------------------------------------------------------------------------


def test_a_data_directory_that_is_private_has_nothing_to_warn_about(started):
    config = AppConfig.load()

    assert datadir.permission_problems(config.home, config.database_url) == []


@pytest.mark.parametrize("name, wrong", [("config.toml", 0o644), ("session.key", 0o644), ("libraryassembler.db", 0o640),
                                         ("config.toml", 0o604), ("session.key", 0o660)])
def test_a_file_readable_by_others_triggers_the_warning_naming_it_and_the_fix(started, name, wrong):
    (started / name).chmod(wrong)
    config = AppConfig.load()

    [problem] = datadir.permission_problems(config.home, config.database_url)

    assert str(started / name) in problem and f"mode {wrong:03o}" in problem
    assert f"chmod 600 {started / name}" in problem and "plain text" in problem


def test_a_data_directory_that_others_can_enter_triggers_the_warning(started):
    started.chmod(0o755)

    [problem] = datadir.permission_problems(started, f"sqlite:///{started / 'libraryassembler.db'}")

    assert str(started) in problem and "mode 755" in problem and f"chmod 700 {started}" in problem


def test_each_open_file_is_its_own_warning(started):
    (started / "config.toml").chmod(0o644)
    (started / "session.key").chmod(0o644)
    started.chmod(0o750)

    assert len(datadir.permission_problems(started, f"sqlite:///{started / 'libraryassembler.db'}")) == 3


def test_a_database_that_is_not_a_file_here_is_not_checked(started):
    assert datadir.permission_problems(started, "postgresql+psycopg://u:p@db/library") == []
    assert datadir.permission_problems(started, "sqlite:///:memory:") == []
    assert datadir.permission_problems(started / "not-there") == []


def test_starting_the_server_logs_each_warning(started, monkeypatch, caplog):
    (started / "config.toml").chmod(0o644)
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: None)
    caplog.set_level(logging.WARNING, logger="libraryassembler")

    server.serve(AppConfig.load())

    assert [record.message for record in caplog.records if record.levelno == logging.WARNING] == [
        next(record.message for record in caplog.records if "config.toml" in record.message)]
    assert "mode 644" in caplog.text


def test_starting_the_server_with_a_private_directory_logs_no_warning(started, monkeypatch, caplog):
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: None)
    caplog.set_level(logging.WARNING, logger="libraryassembler")

    server.serve(AppConfig.load())

    assert [record for record in caplog.records if "plain text" in record.message] == []


# --- the session key ------------------------------------------------------------------------------------------------


def test_the_key_is_made_once_and_is_the_same_on_every_start(home):
    first = AppConfig.load().secret_key
    second = AppConfig.load().secret_key

    assert first == second and len(first) >= 43
    assert (home / "session.key").read_text().strip() == first


def test_two_data_directories_have_two_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "one"))
    one = AppConfig.load().secret_key
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "two"))

    assert AppConfig.load().secret_key != one


def test_secret_key_overrides_the_signing_key_and_nothing_else(home, monkeypatch):
    plain = AppConfig.load()
    monkeypatch.setenv("SECRET_KEY", "household-override")

    overridden = AppConfig.load()

    assert overridden.secret_key == "household-override"
    assert (home / "session.key").read_text().strip() == plain.secret_key, "the file is not touched by the override"
    assert (overridden.database_url, overridden.port, overridden.host) == (plain.database_url, plain.port, plain.host)


def test_a_key_file_that_is_empty_or_too_short_stops_startup_and_names_it(home):
    home.mkdir(mode=0o700)
    (home / "session.key").write_text("short\n")

    with pytest.raises(ConfigError, match=r"session\.key does not hold a usable key"):
        AppConfig.load()
    (home / "session.key").write_text("")
    with pytest.raises(ConfigError, match=r"session\.key"):
        AppConfig.load()


def test_the_key_is_never_in_config_toml_or_logged(home, caplog):
    caplog.set_level(logging.DEBUG)
    key = AppConfig.load().secret_key

    assert key not in (home / "config.toml").read_text()
    assert key not in caplog.text


def test_a_session_survives_a_restart(home, add_member, sign_in):
    first = create_app(AppConfig.load())
    with first.app_context():
        init_db()
    add_member(first, "Ana", role="admin")
    client = first.test_client()
    assert sign_in(client, "Ana").status_code == 303
    assert client.get("/").status_code == 200
    get_engine(first).dispose()

    second = create_app(AppConfig.load())  # a new process would build exactly this
    restarted = second.test_client()
    restarted.set_cookie("libraryassembler_session", client.get_cookie("libraryassembler_session").value)

    assert restarted.get("/").status_code == 200, "signed in across a restart"
    get_engine(second).dispose()


def test_without_the_file_a_restart_would_have_signed_everyone_out(home, add_member, sign_in):
    first = create_app(AppConfig.load())
    with first.app_context():
        init_db()
    add_member(first, "Ana", role="admin")
    client = first.test_client()
    sign_in(client, "Ana")
    cookie = client.get_cookie("libraryassembler_session").value
    (home / "session.key").write_text("a-different-key-which-is-long-enough-to-be-used\n")

    second = create_app(AppConfig.load())
    other = second.test_client()
    other.set_cookie("libraryassembler_session", cookie)

    assert other.get("/").status_code == 303, "a different key does not accept the old cookie"
    get_engine(first).dispose()
    get_engine(second).dispose()
