"""Application configuration utilities."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import os
from pathlib import Path
import secrets
from typing import TYPE_CHECKING

from .members import proxies

if TYPE_CHECKING:  # pragma: no cover
    from flask import Flask


_DEF_DB_FILENAME = "libraryassembler.db"


def _default_secret_key() -> str:
    """Return a secure default secret key.

    The SECRET_KEY environment variable is respected when provided; otherwise a
    new random value is generated so development instances do not share a
    predictable secret.
    """

    env_value = os.getenv("SECRET_KEY")
    if env_value:
        return env_value
    return secrets.token_urlsafe(32)


def data_dir() -> Path:
    """Return the data directory: ``LIBRARYASSEMBLER_HOME`` or a per-user default (ADR 0004)."""
    raw_home = os.getenv("LIBRARYASSEMBLER_HOME")
    if raw_home:
        return Path(raw_home).expanduser()
    state_home = os.getenv("XDG_DATA_HOME")
    base = Path(state_home).expanduser() if state_home else Path.home() / ".local" / "share"
    return base / "libraryassembler"


def _default_database_url() -> str:
    """Build the default database URL for a local SQLite database."""
    db_path = (data_dir() / _DEF_DB_FILENAME).resolve()
    return f"sqlite:///{db_path}"


def _bool_from_env(value: str | None, *, default: bool = False) -> bool:
    """Parse a boolean environment variable."""
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "t", "yes", "y", "on"}


@dataclass(slots=True)
class AppConfig:
    """Configuration container with sane defaults for the application."""

    app_name: str = "LibraryAssembler"
    secret_key: str = field(default_factory=_default_secret_key)
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", _default_database_url()))
    sql_echo: bool = field(default_factory=lambda: _bool_from_env(os.getenv("SQLALCHEMY_ECHO")))
    environment: str = field(default_factory=lambda: os.getenv("FLASK_ENV", os.getenv("ENVIRONMENT", "development")))
    testing: bool = field(default_factory=lambda: _bool_from_env(os.getenv("TESTING")))
    # Where the server listens and the address households reach it at. ADR 0006 puts these in config.toml and
    # lets no environment variable override them, so they have no environment source here: slice 2 fills them
    # from the file. ``base_url`` may carry a sub-path ("https://home.example/library"), which then prefixes
    # every route (see ``asgi.base_path``).
    host: str = "127.0.0.1"
    port: int = 8000
    base_url: str = ""
    # The proxies whose ``X-Forwarded-For`` and (slice 1) sign-in header the library believes: addresses or ranges such
    # as "10.0.0.0/24". ADR 0006 puts them in config.toml; until slice 2 reads that file, this is the only way to set
    # them, and nothing outside the code can. A bad entry stops startup and names itself.
    trusted_proxies: tuple[str, ...] = ()
    # The header a trusted proxy (Authelia, Authentik) puts the signed-in username in. Used only when
    # ``trusted_proxies`` is not empty, so the household's default is off (spec 4.1 and section 8).
    proxy_header: str = "Remote-User"

    def __post_init__(self) -> None:
        proxies.parse(self.trusted_proxies)
        proxies.check_header_name(self.proxy_header)

    @classmethod
    def from_env(cls) -> "AppConfig":
        """Build a configuration object using environment variables."""
        return cls()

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


__all__ = ["AppConfig", "data_dir"]
