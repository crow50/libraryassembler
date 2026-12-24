"""What the System page shows: the configuration as it was read, the running version, and what is wrong with the
data directory (spec section 5, #120).

A service function, so the page, and later the health panel (spec 4.14), say the same. It only reads: the
configuration file is the household's to edit by hand, never from here (ADR 0006).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url

from . import version
from .config import AppConfig
from .datadir import CONFIG_NAME, permission_problems


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    value: str


@dataclass(frozen=True, slots=True)
class SystemInfo:
    #: Where config.toml is, or ``None`` when this application was built in code and not from a file.
    config_path: Path | None
    entries: tuple[Entry, ...]
    version_text: str
    build_date: str
    commit: str
    problems: tuple[str, ...]
    #: Where the backup and restore documents are, and the command that makes a backup.
    docs: str = "docs/restore.md"
    backup_command: str = "libraryassembler backup DIRECTORY"


def _mask(url: str) -> str:
    """A database URL as it may be shown: its password is never displayed (ADR 0006)."""
    return make_url(url).render_as_string(hide_password=True)


def describe(config: AppConfig) -> SystemInfo:
    """The configuration as it was read from config.toml (not as typed: relative paths are resolved), the running
    version, and every permission problem of the data directory."""
    running = version.current()
    entries = (
        Entry("database_url", _mask(config.database_url)),
        Entry("host", config.host),
        Entry("port", str(config.port)),
        Entry("log_level", config.log_level),
        Entry("base_url", config.base_url or "(none)"),
        Entry("trusted_proxies", ", ".join(config.trusted_proxies) or "(none: proxy sign-in is off)"),
        Entry("proxy_header", config.proxy_header),
    )
    home = config.home
    return SystemInfo(
        config_path=home / CONFIG_NAME if home else None,
        entries=entries,
        version_text=running.text,
        build_date=running.date,
        commit=running.commit,
        problems=tuple(permission_problems(home, config.database_url)) if home else (),
    )


__all__ = ["Entry", "SystemInfo", "describe"]
