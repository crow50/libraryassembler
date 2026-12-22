"""The running version: the date and short id of the commit being built, as Plant Dashboard shows it.

``2026-12-22 (80c69d8)``. It is set at build time and never typed in: the build runs ``libraryassembler
stamp-version``, which writes ``_build_info.json`` next to this file from the commit it is
building (``GITHUB_SHA`` in CI, else git). The file is git-ignored and shipped in the package. A checkout that was
never stamped (a developer's) asks git directly; a build with neither says "unknown", which is a build to fix.

The date is the commit's date, so the same commit always reads the same, wherever and whenever it is built.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
STAMP = PACKAGE / "_build_info.json"
UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Version:
    date: str  # the commit's date, YYYY-MM-DD
    commit: str  # the short id, 7 characters

    @property
    def text(self) -> str:
        return f"{self.date} ({self.commit})" if self.commit != UNKNOWN else UNKNOWN

    def __str__(self) -> str:
        return self.text


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def from_git(root: Path | None = None, environ: dict[str, str] | None = None) -> Version | None:
    """The version of the commit checked out at ``root`` (CI names its commit in ``GITHUB_SHA``), or ``None``."""
    root = PACKAGE if root is None else root
    environ = os.environ if environ is None else environ
    commit = environ.get("GITHUB_SHA") or _git(root, "rev-parse", "HEAD")
    date = _git(root, "log", "-1", "--format=%cs")
    if not commit or not date:
        return None
    return Version(date=date, commit=commit[:7])


def read_stamp(path: Path | None = None) -> Version | None:
    try:
        data = json.loads((STAMP if path is None else path).read_text(encoding="utf-8"))
        return Version(date=str(data["date"]), commit=str(data["commit"])[:7])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_stamp(version: Version, path: Path | None = None) -> None:
    stamp = {"date": version.date, "commit": version.commit}
    (STAMP if path is None else path).write_text(json.dumps(stamp) + "\n", encoding="utf-8")


@lru_cache(maxsize=1)
def current() -> Version:
    """The running version: the build's stamp, else git, else unknown."""
    return read_stamp() or from_git() or Version(date=UNKNOWN, commit=UNKNOWN)


def stamp() -> Version | None:
    """Write the build stamp from the commit being built. ``None`` if no commit can be found, and nothing is written."""
    found = from_git()
    if found is not None:
        write_stamp(found)
    return found


def init_app(app) -> None:
    """Give every template the running version, for the layout's footer. ``app`` is the Flask application."""

    @app.context_processor
    def running_version() -> dict:
        return {"app_version": current().text}


__all__ = ["Version", "current", "from_git", "init_app", "read_stamp", "stamp", "write_stamp"]
