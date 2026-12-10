"""Behaviour of AppConfig: what a household can set through the environment."""
from __future__ import annotations

import pytest
from flask import Flask
from libraryassembler import AppConfig

CONFIG_VARIABLES = (
    "SECRET_KEY",
    "DATABASE_URL",
    "LIBRARYASSEMBLER_HOME",
    "SQLALCHEMY_ECHO",
    "FLASK_ENV",
    "ENVIRONMENT",
    "TESTING",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Start every test from an environment with none of the config variables set."""
    for name in CONFIG_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_database_url_from_environment_is_used_as_given(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://house:pw@db.local/library")

    assert AppConfig.from_env().database_url == "postgresql://house:pw@db.local/library"


def test_default_database_lives_in_the_home_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "data"))

    url = AppConfig.from_env().database_url

    assert url == f"sqlite:///{tmp_path / 'data' / 'libraryassembler.db'}"


def test_home_directory_expands_the_users_home_shorthand(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", "~/library-data")

    url = AppConfig.from_env().database_url

    assert url == f"sqlite:///{tmp_path / 'library-data' / 'libraryassembler.db'}"


def test_explicit_database_url_wins_over_the_home_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "sqlite:////somewhere/else.db")

    assert AppConfig.from_env().database_url == "sqlite:////somewhere/else.db"


def test_secret_key_from_environment_is_used(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "household-secret")

    assert AppConfig.from_env().secret_key == "household-secret"


def test_without_a_secret_key_each_instance_gets_its_own_random_one():
    first = AppConfig.from_env().secret_key
    second = AppConfig.from_env().secret_key

    assert first and second
    assert first != second


@pytest.mark.parametrize("variable, attribute", [("TESTING", "testing"), ("SQLALCHEMY_ECHO", "sql_echo")])
@pytest.mark.parametrize("raw", ["1", "true", "TRUE", " yes ", "on", "y", "t"])
def test_switches_read_truthy_spellings_as_on(monkeypatch, variable, attribute, raw):
    monkeypatch.setenv(variable, raw)

    assert getattr(AppConfig.from_env(), attribute) is True


@pytest.mark.parametrize("variable, attribute", [("TESTING", "testing"), ("SQLALCHEMY_ECHO", "sql_echo")])
@pytest.mark.parametrize("raw", ["0", "false", "off", "no", "", "maybe"])
def test_switches_read_anything_else_as_off(monkeypatch, variable, attribute, raw):
    monkeypatch.setenv(variable, raw)

    assert getattr(AppConfig.from_env(), attribute) is False


def test_switches_default_to_off():
    config = AppConfig.from_env()

    assert config.testing is False
    assert config.sql_echo is False


def test_environment_defaults_to_development():
    assert AppConfig.from_env().environment == "development"


def test_environment_name_prefers_flask_env_over_environment(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert AppConfig.from_env().environment == "staging"

    monkeypatch.setenv("FLASK_ENV", "production")
    assert AppConfig.from_env().environment == "production"


def test_apply_puts_the_settings_on_the_flask_app():
    config = AppConfig(
        app_name="Our Shelf",
        secret_key="s3cret",
        database_url="sqlite:////tmp/shelf.db",
        sql_echo=True,
        testing=True,
    )
    app = Flask("config-target")

    config.apply(app)

    assert app.config["APP_NAME"] == "Our Shelf"
    assert app.config["SECRET_KEY"] == "s3cret"
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:////tmp/shelf.db"
    assert app.config["SQLALCHEMY_ECHO"] is True
    assert app.config["TESTING"] is True


def test_default_home_is_a_per_user_location_not_the_package_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)

    url = AppConfig.from_env().database_url

    assert url == f"sqlite:///{tmp_path / '.local' / 'share' / 'libraryassembler' / 'libraryassembler.db'}"
