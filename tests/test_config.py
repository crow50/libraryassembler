"""config.toml: written once, every key spelled out, read strictly, overridden by nothing (#117, ADR 0006, 4.2).

The ticket's tests: a fresh data directory gets a complete config.toml; a malformed file and an unknown key each stop
startup with the key named; listed proxies and the header name take effect without a code change.
"""
from __future__ import annotations

import stat
import tomllib

import pytest
from click.testing import CliRunner
from flask import Flask
from libraryassembler import AppConfig, create_app
from libraryassembler import cli as cli_module
from libraryassembler import config as config_module
from libraryassembler import server
from libraryassembler.config import ConfigError, default_text
from libraryassembler.database import get_engine, init_db

KEYS = ("database_url", "host", "port", "log_level", "base_url", "trusted_proxies", "proxy_header")
VARIABLES = ("SECRET_KEY", "DATABASE_URL", "LIBRARYASSEMBLER_HOME", "SQLALCHEMY_ECHO", "FLASK_ENV", "ENVIRONMENT",
             "TESTING", "XDG_DATA_HOME")


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Start every test from an environment with none of the variables set."""
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "data"
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(path))
    return path


def write(home, text: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(text, encoding="utf-8")


# --- a fresh data directory ---------------------------------------------------------------------------------------


def test_a_fresh_data_directory_gets_a_complete_config_toml(home):
    config = AppConfig.load()

    written = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    assert set(written) == set(KEYS), "every key is spelled out"
    assert written == {"database_url": "sqlite:///libraryassembler.db", "host": "127.0.0.1", "port": 8000,
                       "log_level": "info", "base_url": "", "trusted_proxies": [], "proxy_header": "Remote-User"}
    assert (config.host, config.port, config.log_level, config.base_url) == ("127.0.0.1", 8000, "info", "")
    assert config.trusted_proxies == () and config.proxy_header == "Remote-User"
    assert config.home == home


def test_every_key_has_a_line_saying_what_it_is():
    lines = default_text().splitlines()

    for key in KEYS:
        index = next(i for i, line in enumerate(lines) if line.startswith(f"{key} = "))
        assert lines[index - 1].startswith("# "), key


def test_the_data_directory_and_the_file_are_made_for_their_owner_alone(home):
    AppConfig.load()

    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert stat.S_IMODE((home / "config.toml").stat().st_mode) == 0o600


def test_the_data_directory_is_made_with_the_folders_above_it(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "a" / "b" / "data"))

    AppConfig.load()

    assert (tmp_path / "a" / "b" / "data" / "config.toml").is_file()


def test_the_file_is_never_rewritten(home):
    write(home, 'port = 9000\n# my own note\n')
    before = (home / "config.toml").read_text()

    AppConfig.load()
    AppConfig.load()

    assert (home / "config.toml").read_text() == before


def test_an_existing_file_with_fewer_keys_is_read_with_the_defaults_for_the_rest(home):
    write(home, 'port = 9000\n')

    config = AppConfig.load()

    assert config.port == 9000 and config.host == "127.0.0.1" and config.log_level == "info"


def test_the_default_home_is_a_per_user_location_not_the_package_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    config = AppConfig.load()

    assert config.home == tmp_path / ".local" / "share" / "libraryassembler"
    assert (config.home / "config.toml").is_file()


def test_the_home_variable_expands_the_users_home_shorthand(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", "~/library-data")

    assert AppConfig.load().home == tmp_path / "library-data"


def test_the_xdg_data_home_is_respected_when_there_is_no_home_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    assert AppConfig.load().home == tmp_path / "xdg" / "libraryassembler"


# --- the database --------------------------------------------------------------------------------------------------


def test_the_default_database_is_inside_the_data_directory_whatever_its_name(home):
    config = AppConfig.load()

    assert config.database_url == f"sqlite:///{home.resolve() / 'libraryassembler.db'}"


def test_a_restored_data_directory_finds_its_database_where_it_now_is(tmp_path, monkeypatch):
    first, second = tmp_path / "old-machine", tmp_path / "new-machine"
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(first))
    AppConfig.load()
    second.mkdir()
    (second / "config.toml").write_text((first / "config.toml").read_text())
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(second))

    assert AppConfig.load().database_url == f"sqlite:///{second.resolve() / 'libraryassembler.db'}"


def test_an_absolute_sqlite_path_and_another_engine_are_used_as_written(home):
    write(home, 'database_url = "sqlite:////somewhere/else.db"\n')
    assert AppConfig.load().database_url == "sqlite:////somewhere/else.db"

    write(home, 'database_url = "postgresql+psycopg://house:pw@db.local/library"\n')
    assert AppConfig.load().database_url == "postgresql+psycopg://house:pw@db.local/library"


def test_a_database_url_that_is_not_one_stops_startup_and_names_it(home):
    write(home, 'database_url = "this is not a url"\n')

    with pytest.raises(ConfigError, match=r"database_url 'this is not a url' is not a database URL"):
        AppConfig.load()


# --- nothing overrides the file -----------------------------------------------------------------------------------


def test_no_environment_variable_overrides_a_value_in_the_file(home, monkeypatch):
    write(home, 'database_url = "sqlite:////from/the/file.db"\nport = 9100\n')
    monkeypatch.setenv("DATABASE_URL", "postgresql://elsewhere/db")
    monkeypatch.setenv("PORT", "1")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    config = AppConfig.load()

    assert (config.database_url, config.port, config.host, config.log_level) == (
        "sqlite:////from/the/file.db", 9100, "127.0.0.1", "info")


def test_the_secret_key_variable_overrides_the_signing_key_and_nothing_else(home, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "household-secret")

    config = AppConfig.load()

    assert config.secret_key == "household-secret"
    assert config.database_url.endswith("libraryassembler.db")


def test_the_development_switches_are_not_keys_of_the_file(home, monkeypatch):
    monkeypatch.setenv("TESTING", "yes")
    monkeypatch.setenv("SQLALCHEMY_ECHO", "on")

    config = AppConfig.load()

    assert config.testing is True and config.sql_echo is True
    assert "testing" not in (home / "config.toml").read_text()


@pytest.mark.parametrize("variable, attribute", [("TESTING", "testing"), ("SQLALCHEMY_ECHO", "sql_echo")])
@pytest.mark.parametrize("raw, expected", [("1", True), ("true", True), (" yes ", True), ("on", True),
                                           ("0", False), ("off", False), ("", False), ("maybe", False)])
def test_the_switches_read_truthy_spellings_as_on_and_the_rest_as_off(monkeypatch, variable, attribute, raw, expected):
    monkeypatch.setenv(variable, raw)

    assert getattr(AppConfig(), attribute) is expected


def test_the_environment_name_prefers_flask_env_over_environment(monkeypatch):
    assert AppConfig().environment == "development"
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert AppConfig().environment == "staging"
    monkeypatch.setenv("FLASK_ENV", "production")
    assert AppConfig().environment == "production"


# --- strict reading --------------------------------------------------------------------------------------------------


def test_a_file_that_is_not_toml_stops_startup_and_says_where(home):
    write(home, 'port = 8000\nhost = "unterminated\n')

    with pytest.raises(ConfigError) as refused:
        AppConfig.load()

    message = str(refused.value)
    assert str(home / "config.toml") in message and "not valid TOML" in message and "line 2" in message


def test_an_unknown_key_stops_startup_and_names_it(home):
    write(home, 'port = 8000\nprot = 9000\n')

    with pytest.raises(ConfigError) as refused:
        AppConfig.load()

    assert "'prot'" in str(refused.value) and "the library does not know" in str(refused.value)
    assert "port" in str(refused.value).split("The keys are")[1]


def test_several_unknown_keys_are_all_named(home):
    write(home, 'one = 1\ntwo = 2\n')

    with pytest.raises(ConfigError, match=r"'one', 'two'"):
        AppConfig.load()


def test_a_section_is_an_unknown_key_too(home):
    write(home, '[server]\nport = 9000\n')

    with pytest.raises(ConfigError, match="'server'"):
        AppConfig.load()


@pytest.mark.parametrize("line, key", [
    ('port = "8000"', "port"), ("port = 0", "port"), ("port = 70000", "port"), ("port = true", "port"),
    ("port = 80.5", "port"), ("host = 5", "host"), ('host = ""', "host"), ("log_level = 3", "log_level"),
    ('log_level = "loud"', "log_level"), ("base_url = 4", "base_url"), ('base_url = "not a url"', "base_url"),
    ('base_url = "https://x.example/a/../b"', "base_url"), ('trusted_proxies = "10.0.0.5"', "trusted_proxies"),
    ("trusted_proxies = [5]", "trusted_proxies"), ('trusted_proxies = ["10.0.0.999"]', "trusted_proxies"),
    ('proxy_header = "Remote User"', "proxy_header"), ("proxy_header = 1", "proxy_header"),
])
def test_a_value_that_will_not_do_stops_startup_and_names_its_key(home, line, key):
    write(home, line + "\n")

    with pytest.raises(ConfigError) as refused:
        AppConfig.load()

    assert key in str(refused.value) and str(home / "config.toml") in str(refused.value)


def test_a_file_that_cannot_be_read_as_text_is_reported(home):
    home.mkdir(parents=True)
    (home / "config.toml").write_bytes(b"\xff\xfe\x00port = 1")

    with pytest.raises(ConfigError, match="cannot be read|not valid TOML"):
        AppConfig.load()


# --- what the values do -------------------------------------------------------------------------------------------


def test_listed_proxies_and_the_header_name_take_effect_without_a_code_change(home, add_member):
    write(home, 'trusted_proxies = ["10.0.0.5"]\nproxy_header = "X-Authentik-Username"\n'
                'database_url = "sqlite:///members.db"\n')
    app = create_app(AppConfig.load())
    with app.app_context():
        init_db()
    add_member(app, "Ana", role="admin")
    client = app.test_client()

    plain = client.get("/", environ_overrides={"REMOTE_ADDR": "10.0.0.5", "HTTP_REMOTE_USER": "Ana"})
    named = client.get("/", environ_overrides={"REMOTE_ADDR": "10.0.0.5", "HTTP_X_AUTHENTIK_USERNAME": "Ana"})
    elsewhere = app.test_client().get(
        "/", environ_overrides={"REMOTE_ADDR": "192.168.1.9", "HTTP_X_AUTHENTIK_USERNAME": "Ana"})

    assert plain.status_code == 303 and named.status_code == 200 and elsewhere.status_code == 303
    get_engine(app).dispose()


def test_the_proxy_sign_in_is_off_until_proxies_are_listed(home):
    config = AppConfig.load()

    assert config.trusted_proxies == ()
    app = create_app(config)
    assert app.config["TRUSTED_PROXIES"] == ()


def test_cookies_are_secure_when_the_base_url_in_the_file_is_https(home):
    write(home, 'base_url = "https://home.example/library"\n')
    secure = create_app(AppConfig.load())
    write(home, 'base_url = "http://nas.local:8000"\n')
    plain = create_app(AppConfig.load())

    assert secure.config["SESSION_COOKIE_SECURE"] is True
    assert plain.config["SESSION_COOKIE_SECURE"] is False


def test_the_server_listens_where_the_file_says_and_logs_at_its_level(home, monkeypatch):
    write(home, 'host = "0.0.0.0"\nport = 8123\nlog_level = "warning"\nbase_url = "https://home.example/lib"\n')
    calls = []
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: calls.append(kwargs))

    result = CliRunner().invoke(cli_module.cli, ["serve"])

    assert result.exit_code == 0, result.output
    assert (calls[0]["host"], calls[0]["port"], calls[0]["log_level"], calls[0]["workers"]) == (
        "0.0.0.0", 8123, "warning", 1)


def test_apply_puts_the_settings_on_the_flask_app():
    config = AppConfig(app_name="Our Shelf", secret_key="s3cret", database_url="sqlite:////tmp/shelf.db",
                       sql_echo=True, testing=True, log_level="debug")
    app = Flask("config-target")

    config.apply(app)

    assert app.config["APP_NAME"] == "Our Shelf" and app.config["SECRET_KEY"] == "s3cret"
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:////tmp/shelf.db"
    assert app.config["SQLALCHEMY_ECHO"] is True and app.config["TESTING"] is True
    assert app.config["LOG_LEVEL"] == "debug"


def test_without_a_secret_key_each_instance_gets_its_own_random_one():
    first, second = AppConfig().secret_key, AppConfig().secret_key

    assert first and second and first != second


# --- the command line -------------------------------------------------------------------------------------------


def test_the_home_flag_names_the_data_directory_and_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "from-the-variable"))
    target = tmp_path / "from-the-flag"

    result = CliRunner().invoke(cli_module.cli, ["--home", str(target), "init-db"])

    assert result.exit_code == 0, result.output
    assert (target / "config.toml").is_file() and (target / "libraryassembler.db").is_file()
    assert not (tmp_path / "from-the-variable").exists()


def test_a_bad_file_stops_every_command_with_the_problem_and_no_traceback(home):
    write(home, "colour = 'red'\n")

    for command in (["init-db"], ["serve"], ["reset-password", "Ana"]):
        result = CliRunner().invoke(cli_module.cli, command, input="x\nx\n")
        assert result.exit_code == 1, command
        assert "'colour'" in result.output and "Traceback" not in result.output


def test_the_module_keeps_a_list_of_log_levels_the_file_may_use():
    assert config_module.LOG_LEVELS == ("debug", "info", "warning", "error", "critical")
