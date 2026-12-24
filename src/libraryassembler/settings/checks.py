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


__all__ = ["readable_folder"]
