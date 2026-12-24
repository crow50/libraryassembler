"""Startup configuration: ``config.toml`` in the data directory (ADR 0006, spec 4.2, #117).

The file holds what the library must know before it can read its database: where the database is, where to listen, how
loudly to log, the address households reach it at, and which proxies to believe. The library writes it **once**, on the
first start, with every key spelled out, and never rewrites it; the household edits it by hand. Reading is strict: a
file that is not TOML, a key that is not one of these, or a value that will not do stops startup and says which.

The only thing outside the file that matters is ``LIBRARYASSEMBLER_HOME``, which says where the data directory is.
Nothing overrides the file, so no two places can disagree. (``SECRET_KEY`` overrides the session signing key and
nothing else, ADR 0006.)

Household settings (what to download, where the roots are) are not here: they live in the database (``settings/``).
"""
from __future__ import annotations

import json
import os
import secrets
import tomllib
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from .datadir import CONFIG_NAME, DATABASE_NAME, KeyFileError, data_dir, ensure_data_dir, session_key, write_new_file
from .members import proxies

if TYPE_CHECKING:  # pragma: no cover
    from flask import Flask

#: Levels the log can be set to, in the file and for uvicorn.
LOG_LEVELS = ("debug", "info", "warning", "error", "critical")


class ConfigError(Exception):
    """The configuration cannot be used. The message names the file, the key and what is wrong with it."""


def _bool_from_env(value: str | None, *, default: bool = False) -> bool:
    """Parse a boolean environment variable (the development switches, which are not in the file)."""
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "t", "yes", "y", "on"}


def _default_secret_key() -> str:
    """The session signing key when none was given: ``SECRET_KEY`` if set, else a new random one."""
    env_value = os.getenv("SECRET_KEY")
    if env_value:
        return env_value
    return secrets.token_urlsafe(32)


def _default_database_url() -> str:
    """The default database: a SQLite file in the data directory."""
    return f"sqlite:///{(data_dir() / DATABASE_NAME).resolve()}"


@dataclass(slots=True)
class AppConfig:
    """What the application is started with. ``AppConfig.load()`` reads it from ``config.toml``."""

    app_name: str = "LibraryAssembler"
    secret_key: str = field(default_factory=_default_secret_key)
    database_url: str = field(default_factory=_default_database_url)
    # Development switches. They are not keys of the file, and the file does not know them.
    sql_echo: bool = field(default_factory=lambda: _bool_from_env(os.getenv("SQLALCHEMY_ECHO")))
    environment: str = field(default_factory=lambda: os.getenv("FLASK_ENV", os.getenv("ENVIRONMENT", "development")))
    testing: bool = field(default_factory=lambda: _bool_from_env(os.getenv("TESTING")))
    # The keys of config.toml.
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "info"
    #: May carry a sub-path ("https://home.example/library"), which then prefixes every route (``asgi.base_path``).
    base_url: str = ""
    #: The proxies whose ``X-Forwarded-For`` and sign-in header are believed: addresses or ranges such as
    #: "10.0.0.0/24". Empty means none, and the proxy sign-in is off (spec 4.1).
    trusted_proxies: tuple[str, ...] = ()
    #: The header a trusted proxy (Authelia, Authentik) puts the signed-in username in.
    proxy_header: str = "Remote-User"
    #: The data directory this configuration was read from; ``None`` for one built in code (a test).
    home: Path | None = None

    def __post_init__(self) -> None:
        proxies.parse(self.trusted_proxies)
        proxies.check_header_name(self.proxy_header)

    @classmethod
    def load(cls, home: Path | None = None) -> "AppConfig":
        """Read ``config.toml`` from the data directory, writing it first if this is the first start.

        Raises ``ConfigError`` for a file that cannot be used.
        """
        home = ensure_data_dir(Path(home) if home is not None else data_dir())
        path = home / CONFIG_NAME
        write_new_file(path, default_text())
        values = _read(path, home)
        try:
            # SECRET_KEY overrides the signing key and nothing else (ADR 0006); the file is still made, so the key
            # a start without the variable would use is the same one every time.
            key = session_key(home)
        except KeyFileError as error:
            raise ConfigError(str(error)) from error
        return cls(**values, secret_key=os.getenv("SECRET_KEY") or key, home=home)

    def apply(self, app: "Flask") -> None:
        """Apply the configuration to a Flask application instance."""
        app.config.update(
            APP_NAME=self.app_name,
            SECRET_KEY=self.secret_key,
            SQLALCHEMY_DATABASE_URI=self.database_url,
            SQLALCHEMY_ECHO=self.sql_echo,
            ENV=self.environment,
            TESTING=self.testing,
            BASE_URL=self.base_url,
            TRUSTED_PROXIES=proxies.parse(self.trusted_proxies),
            PROXY_HEADER=self.proxy_header,
            LOG_LEVEL=self.log_level,
            DATA_DIR=self.home,
            # The session cookie (spec 4.1): not readable by scripts, not sent along with another site's forms, and
            # secure when the household serves the library over https. Its name is the library's own, because the
            # household's proxy may put several apps on one host and cookies are shared across paths.
            SESSION_COOKIE_NAME="libraryassembler_session",
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
            SESSION_COOKIE_SECURE=self.base_url.strip().lower().startswith("https://"),
            PERMANENT_SESSION_LIFETIME=timedelta(days=30),
            # A form's token lasts as long as the session it was made in, so a form left open does not go stale.
            WTF_CSRF_TIME_LIMIT=None,
        )


# --- the file -----------------------------------------------------------------------------------------------------

#: The keys of config.toml, with the text the library writes for each on the first start.
_DEFAULTS: dict[str, Any] = {
    "database_url": f"sqlite:///{DATABASE_NAME}",
    "host": "127.0.0.1",
    "port": 8000,
    "log_level": "info",
    "base_url": "",
    "trusted_proxies": [],
    "proxy_header": "Remote-User",
}

_COMMENTS = {
    "database_url": (
        "Where the database is. A SQLite file is the default; a path that is not absolute is inside this data\n"
        "# directory, so a backup restored somewhere else still finds its database. For PostgreSQL write\n"
        "# postgresql+psycopg://user:password@host/dbname (the password is stored here in plain text; see ADR 0006)."),
    "host": "The address to listen on. 127.0.0.1 is this machine only; 0.0.0.0 is every interface.",
    "port": "The port to listen on.",
    "log_level": "debug, info, warning, error or critical.",
    "base_url": (
        "The address households open the library at, with a sub-path if the proxy gives it one, such as\n"
        "# https://home.example/library. Empty when it is reached directly. Cookies are secure when this is https."),
    "trusted_proxies": (
        "Reverse proxies the library believes, as addresses or ranges, such as [\"10.0.0.5\", \"10.1.0.0/24\"].\n"
        "# Only a request from one of these may name its client in X-Forwarded-For or sign a member in with the\n"
        "# header below. Empty: the header is never believed and proxy sign-in is off."),
    "proxy_header": "The header a trusted proxy (Authelia, Authentik) puts the signed-in username in.",
}


def _toml_value(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return json.dumps(value)  # a JSON string, number or boolean is also a TOML one


def default_text() -> str:
    """The file the first start writes: every key, spelled out, each with a line saying what it is."""
    lines = [
        "# LibraryAssembler startup configuration (docs/adr/0006).",
        "#",
        "# The library writes this file once, on the first start, and never rewrites it. Edit it by hand and",
        "# restart. A key it does not know, or a value that will not do, stops startup and names the problem.",
        "# Household settings (roots, formats, the API switch) are not here: they are in the Settings pages.",
        "",
    ]
    for key, value in _DEFAULTS.items():
        lines += [f"# {_COMMENTS[key]}", f"{key} = {_toml_value(value)}", ""]
    return "\n".join(lines)


def _read(path: Path, home: Path) -> dict[str, Any]:
    """The values of ``config.toml``, checked. Keys it leaves out take the defaults above."""
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from error
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} cannot be read: {error}") from error
    unknown = sorted(set(document) - set(_DEFAULTS))
    if unknown:
        raise ConfigError(f"{path} has {'a key' if len(unknown) == 1 else 'keys'} the library does not know: "
                          f"{', '.join(repr(key) for key in unknown)}. The keys are {', '.join(_DEFAULTS)}.")
    values = {**_DEFAULTS, **document}
    return {
        "database_url": _database_url(path, values["database_url"], home),
        "host": _text(path, "host", values["host"], allow_empty=False),
        "port": _port(path, values["port"]),
        "log_level": _log_level(path, values["log_level"]),
        "base_url": _base_url(path, values["base_url"]),
        "trusted_proxies": _proxies(path, values["trusted_proxies"]),
        "proxy_header": _header(path, values["proxy_header"]),
    }


def _text(path: Path, key: str, value: Any, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{path}: {key} must be text, not {type(value).__name__} ({value!r})")
    if not allow_empty and not value.strip():
        raise ConfigError(f"{path}: {key} must not be empty")
    return value.strip()


def _database_url(path: Path, value: Any, home: Path) -> str:
    text = _text(path, "database_url", value, allow_empty=False)
    try:
        url = make_url(text)
    except ArgumentError as error:
        raise ConfigError(f"{path}: database_url {text!r} is not a database URL ({error})") from error
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        absolute = Path(url.database)
        if not absolute.is_absolute():
            url = url.set(database=str((home / absolute).resolve()))
    return url.render_as_string(hide_password=False)


def _port(path: Path, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ConfigError(f"{path}: port must be a whole number from 1 to 65535, not {value!r}")
    return value


def _log_level(path: Path, value: Any) -> str:
    text = _text(path, "log_level", value, allow_empty=False).lower()
    if text not in LOG_LEVELS:
        raise ConfigError(f"{path}: log_level {value!r} is not one of {', '.join(LOG_LEVELS)}")
    return text


def _base_url(path: Path, value: Any) -> str:
    from .asgi import base_path

    text = _text(path, "base_url", value)
    try:
        base_path(text)
    except ValueError as error:
        raise ConfigError(f"{path}: {error}") from error
    return text


def _proxies(path: Path, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{path}: trusted_proxies must be a list of addresses or ranges, such as "
                          f"[\"10.0.0.5\"], not {value!r}")
    try:
        proxies.parse(value)
    except ValueError as error:
        raise ConfigError(f"{path}: {error}") from error
    return tuple(value)


def _header(path: Path, value: Any) -> str:
    text = _text(path, "proxy_header", value, allow_empty=False)
    try:
        return proxies.check_header_name(text)
    except ValueError as error:
        raise ConfigError(f"{path}: {error}") from error


__all__ = ["AppConfig", "ConfigError", "LOG_LEVELS", "data_dir", "default_text"]
