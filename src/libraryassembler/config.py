"""Application configuration utilities."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import secrets
from typing import TYPE_CHECKING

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
        )


__all__ = ["AppConfig", "data_dir"]
