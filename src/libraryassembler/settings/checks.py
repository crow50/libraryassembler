"""Checks a setting's value must pass beyond its type: things true of the machine, not of the number or the text."""
from __future__ import annotations

import os
from pathlib import Path

from ..refusal import Refusal


def readable_folder(value: str) -> None:
    """A folder the library may read: it exists, is a directory, and this process can list it (ADR 0007)."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise Refusal("setting_invalid", {"setting": "Drop folder", "problem": "must be a full path, starting with /"})
    if not path.is_dir():
        raise Refusal("setting_invalid", {"setting": "Drop folder", "problem": f"is not a folder that exists: {path}"})
    if not os.access(path, os.R_OK | os.X_OK):
        raise Refusal("setting_invalid",
                      {"setting": "Drop folder", "problem": f"cannot be read by the library: {path}"})


def http_address(value: str) -> None:
    """An http or https address with a host and no login, query or fragment in it (a key has its own field)."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(value.strip())
        parts.port  # noqa: B018 (raises ValueError for a bad port)
    except ValueError:
        raise Refusal("setting_invalid", {"setting": "Prowlarr address", "problem": "is not an address"}) from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Refusal("setting_invalid", {"setting": "Prowlarr address",
                                          "problem": "must start with http:// or https:// and name a host"})
    if parts.username or parts.password or parts.query or parts.fragment:
        raise Refusal("setting_invalid", {"setting": "Prowlarr address",
                                          "problem": "must not hold a login, a query or a fragment"})


__all__ = ["http_address", "readable_folder"]
