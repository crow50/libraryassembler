"""The household settings: what each is, its type and its default (spec section 6, ADR 0006, #119).

A **household setting** lives in the database and is changed in the Settings pages by an admin. This module is the one
list of them. Each has a type, a default (so reading one never depends on whether it was ever saved), the group of
pages it is edited in (spec section 5), and whether it is a **secret**. Startup configuration is not here: that is
``config.toml`` (``config.py``).

A slice adds its settings by registering them here, with the slice that reads them, so the store and the pages need no
change. The groups are the ones section 5 names; a group with no settings yet has no page yet.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from . import checks


class Type(StrEnum):
    BOOL = "bool"
    INT = "whole number"
    FLOAT = "number"
    TEXT = "text"
    CHOICE = "choice"
    LIST = "list"  # a list of text, one a line on the page
    SECRET = "secret"  # text that is write-only on the page: shown as set or not set, never shown


@dataclass(frozen=True, slots=True)
class Group:
    """A page of settings under Settings, as section 5 groups them."""

    slug: str
    title: str
    about: str


GROUPS: dict[str, Group] = {group.slug: group for group in (
    Group("library", "Library", "Roots, formats and layouts, the drop folder, where files are placed, and how long "
                                "removed copies are kept."),
    Group("downloading", "Downloading", "How the library searches and grabs: limits, timeouts, seeding and follows."),
    Group("metadata", "Metadata", "Where the library looks up books and audiobooks."),
    Group("system", "System", "The library itself: what it is running, and the switch for the API."),
)}


@dataclass(frozen=True, slots=True)
class Setting:
    """One household setting."""

    key: str
    type: Type
    default: Any
    group: str
    label: str
    help: str = ""
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    #: Kept in the store like any setting but on no settings page: the library's own memory of a choice, such as the
    #: checklist items an admin dismissed.
    hidden: bool = False
    #: A secret is stored in plain text behind owner-only file permissions (ADR 0006) and is never returned, recorded
    #: or logged: the page says "set" or "not set".
    secret: bool = False
    #: Whether the value may be absent (off): a drop folder that is not set, for one.
    nullable: bool = False
    #: Further checks of a value that has the right type, such as a folder that must exist. Raises ``Refusal``.
    check: Callable[[Any], None] | None = field(default=None, compare=False, repr=False)
    #: What a save needs done first, such as making a root's working folder. Runs once every value has passed its
    #: checks and before any is stored, so if it refuses, nothing was written. Raises ``Refusal``.
    prepare: Callable[[Any], None] | None = field(default=None, compare=False, repr=False)


REGISTRY: dict[str, Setting] = {}

#: Checks that look at several settings together, such as two roots that must not overlap. Each is given the session
#: and the values about to be saved (only those changing), and raises ``Refusal``; it reads the rest from the store.
Validator = Callable[[Any, dict[str, Any]], None]
VALIDATORS: list[Validator] = []


def _absolute(value: str, label: str) -> None:
    """A folder named in a setting must be a full path."""
    from pathlib import Path

    if not Path(value).expanduser().is_absolute():
        from ..refusal import Refusal

        raise Refusal("setting_invalid", {"setting": label, "problem": "must be a full path, starting with /"})


def register_validator(validator: Validator) -> None:
    if validator not in VALIDATORS:
        VALIDATORS.append(validator)


def register(*settings: Setting) -> None:
    """Add settings to the list. A key is registered once; a group must be one of ``GROUPS``."""
    for setting in settings:
        if setting.key in REGISTRY:
            raise ValueError(f"setting {setting.key!r} is already registered")
        if setting.group not in GROUPS:
            raise ValueError(f"setting {setting.key!r} is in group {setting.group!r}, which is not one of "
                             f"{', '.join(GROUPS)}")
        if setting.type is Type.SECRET:
            setting = _as_secret(setting)
        REGISTRY[setting.key] = setting


def _as_secret(setting: Setting) -> Setting:
    from dataclasses import replace

    return replace(setting, secret=True, nullable=True, default=None)


def get(key: str) -> Setting:
    """The setting with this key. ``KeyError`` if there is none: the list is closed."""
    try:
        return REGISTRY[key]
    except KeyError:
        raise KeyError(f"{key!r} is not a household setting") from None


def in_group(slug: str) -> list[Setting]:
    """The settings on a group's page, in the order they were registered. Hidden ones are not on any page."""
    return [setting for setting in REGISTRY.values() if setting.group == slug and not setting.hidden]


#: Groups with a page of their own, which exists whether or not the group has settings.
OWN_PAGE = frozenset({"system"})


def groups_with_settings() -> list[Group]:
    """The groups that have a page: those with a setting, and those with a page of their own."""
    return [group for group in GROUPS.values() if in_group(group.slug) or group.slug in OWN_PAGE]


# --- section 6 ----------------------------------------------------------------------------------------------------

PLACEMENTS = ("default", "move", "hardlink", "copy")

register(
    # Downloading
    Setting("stall_timeout_hours", Type.INT, 24, "downloading", "Stall timeout (hours)",
            "A torrent that makes no progress for this long is removed, blocklisted and searched again.",
            minimum=1, maximum=24 * 365),
    Setting("retry_cap", Type.INT, 5, "downloading", "Retry cap",
            "Failed, blocklisted grabs of one media before it needs attention.", minimum=1, maximum=100),
    Setting("max_concurrent_grabs", Type.INT, 3, "downloading", "Most grabs at once", minimum=1, maximum=50),
    Setting("seed_ratio", Type.FLOAT, 1.0, "downloading", "Seed goal: ratio",
            "Used when the indexer gives none. Seeding ends at the ratio or the days, whichever comes first.",
            minimum=0, maximum=100),
    Setting("seed_days", Type.INT, 7, "downloading", "Seed goal: days", minimum=0, maximum=3650),
    Setting("prowlarr_url", Type.TEXT, None, "downloading", "Prowlarr address",
            "Optional. Where Prowlarr answers, such as http://localhost:9696. The library reads its list of indexers "
            "once a day; it never changes Prowlarr.", nullable=True, check=checks.http_address),
    Setting("prowlarr_api_key", Type.SECRET, None, "downloading", "Prowlarr API key",
            "From Prowlarr, Settings, General. Kept in plain text in the database, behind the data directory's "
            "permissions, and never shown again."),
    Setting("follow_sync_days", Type.INT, 7, "downloading", "Follow sync interval (days)",
            "How often followed authors and series are checked for new entries.", minimum=1, maximum=365),
    Setting("follow_batch_threshold", Type.INT, 10, "downloading", "Large follow batch",
            "A sync that finds more new entries than this turns the batch into suggestions.", minimum=1, maximum=1000),
    # Library
    Setting("retention_mode", Type.CHOICE, "days", "library", "Recycle area and leftovers",
            "What happens to removed and replaced copies and to leftovers, after the days below.",
            choices=("days", "keep", "delete_now")),
    Setting("retention_days", Type.INT, 14, "library", "Days to keep them", minimum=1, maximum=3650),
    Setting("upload_max_file_gb", Type.FLOAT, 2.0, "library", "Browser upload: largest file (GB)",
            "Anything larger goes through the drop folder.", minimum=0.1, maximum=100),
    Setting("upload_max_files", Type.INT, 100, "library", "Browser upload: most files at once", minimum=1,
            maximum=10000),
    Setting("drop_folder", Type.TEXT, None, "library", "Drop folder",
            "Optional, off when empty. Files put here are noticed, copied into the library, checked and then removed "
            "from it. It may be on another disk. For both kinds.", nullable=True, check=checks.readable_folder),
    Setting("household_language", Type.TEXT, "English", "library", "Household language",
            "The language follows of authors prefer."),
    *(Setting(f"placement_{source}", Type.CHOICE, "default", "library", f"Placement from {label}",
              "How a file gets from where it arrived into the library: the default for the source, or always move, "
              "hardlink or copy.", choices=PLACEMENTS)
      for source, label in (("usenet", "Usenet"), ("torrent", "torrents"), ("upload", "uploads and the drop folder"),
                            ("adoption", "an adopted library"))),
    # System
    Setting("api_enabled", Type.BOOL, True, "system", "The API is on",
            "When off, every call to /api/v1 that needs a key is refused with the reason \"API switched off\", "
            "whatever the key. The health check and the API document still answer. The pages are not affected."),
    # Backups (#267, ADR 0006): one routine, run by the command, the button and the schedule.
    Setting("backup_folder", Type.TEXT, None, "system", "Backup folder",
            "Where backups go, as a full path. Empty means a folder called backups inside the data directory. A folder "
            "on another disk is safer: a backup next to the data it copies does not survive that disk. A backup holds "
            "every secret in plain text, so the folder must be private.", nullable=True, check=lambda value: _absolute(
                value, "Backup folder")),
    Setting("backup_schedule", Type.CHOICE, "off", "system", "Back up automatically",
            "Off, daily or weekly, at a quiet time. The same routine as the button.",
            choices=("off", "daily", "weekly")),
    Setting("backup_keep", Type.INT, 7, "system", "Backups to keep",
            "Once there are more than this, the oldest are removed after a new one is made. Only folders this library "
            "made are ever removed.", minimum=1, maximum=365),
    Setting("backup_last_ok", Type.TEXT, None, "system", "Last good backup", hidden=True, nullable=True),
    Setting("backup_last_try", Type.TEXT, None, "system", "Last backup attempt", hidden=True, nullable=True),
    Setting("backup_last_error", Type.TEXT, None, "system", "Why the last backup failed", hidden=True,
            nullable=True),
    # The library's own memory
    Setting("checklist_dismissed", Type.LIST, [], "system", "Dismissed checklist items", hidden=True, nullable=True),
    # Metadata
    Setting("open_library_enabled", Type.BOOL, True, "metadata", "Look books up at Open Library",
            "On by default; it needs no account. When off, the library makes no request to Open Library and "
            "looking a book up says so."),
    Setting("audnexus_enabled", Type.BOOL, True, "metadata", "Look audiobooks up at Audnexus",
            "On by default; it needs no account and answers by ASIN. When off, the library makes no request to "
            "Audnexus."),
    Setting("hardcover_token", Type.SECRET, None, "metadata", "Hardcover token",
            "Optional. Gives series, narrators and audiobook search. Kept in plain text in the database, "
            "behind the data directory's permissions, and never shown again."),
)

__all__ = ["GROUPS", "Group", "OWN_PAGE", "PLACEMENTS", "REGISTRY", "Setting", "Type", "get",
           "groups_with_settings", "in_group", "register"]
