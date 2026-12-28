"""Reading and changing household settings (ADR 0006, spec 4.2, #119).

Service functions the Settings pages call (and, for reading, anything that needs a setting). Changing is for admins
only. Every change is recorded on the provenance spine through the settings-change recording: who, when, old to new, and
for a **secret** only that it changed (ADR 0006), so a secret is never in History.

The **write-only secret pattern**: a page shows a secret as "set" or "not set" with a field to replace it and a box to
clear it. Leaving the field blank changes nothing, and "Test connection" then uses the stored value
(``resolve_secret``). A secret is never in a view, a flash message, a refusal, a log line or an API response; the views
this module returns have no place to hold one.

Like every service, a change checks everything first and writes after (``refusal.py``), so a form with one bad field
changes nothing.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from ..members.roles import Area, require
from ..members.service import Acting
from ..provenance import recording
from ..refusal import Refusal
from .models import SettingRow
from .registry import VALIDATORS, Setting, Type, get as definition, in_group

_MAX_TEXT = 500
_MAX_SECRET = 2000


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- reading ----------------------------------------------------------------------------------------------------


def get(session: Session, key: str) -> Any:
    """The value of a setting: what was saved, else its default. For a secret it is the stored secret, so only code
    that talks to the service the secret is for should ask; pages use ``view``."""
    setting = definition(key)
    row = session.get(SettingRow, key)
    return json.loads(row.value) if row is not None else setting.default


def resolve_secret(session: Session, key: str, submitted: str | None) -> str | None:
    """The secret to use for a "Test connection": what was typed in the field, else the stored one."""
    if submitted is not None and submitted.strip():
        return submitted.strip()
    return get(session, key)


@dataclass(frozen=True, slots=True)
class View:
    """A setting as a page shows it. A secret has no ``value``: only whether it is ``is_set``."""

    key: str
    label: str
    help: str
    type: Type
    choices: tuple[str, ...]
    minimum: float | None
    maximum: float | None
    secret: bool
    nullable: bool
    value: Any
    is_set: bool


def view(session: Session, key: str) -> View:
    setting = definition(key)
    value = get(session, key)
    shown = None if setting.secret else value
    return View(setting.key, setting.label, setting.help, setting.type, setting.choices, setting.minimum,
                setting.maximum, setting.secret, setting.nullable, shown, value is not None)


def group_views(session: Session, slug: str) -> list[View]:
    return [view(session, setting.key) for setting in in_group(slug)]


# --- checking a value ----------------------------------------------------------------------------------------------


def _invalid(setting: Setting, problem: str) -> Refusal:
    return Refusal("setting_invalid", {"setting": setting.label, "problem": problem})


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def validate(setting: Setting, value: Any) -> Any:
    """The value as it is kept, or a refusal naming the setting and what is wrong. Never repeats a secret."""
    if value is None:
        if setting.nullable:
            return None
        raise _invalid(setting, "needs a value")
    kind = setting.type
    if kind is Type.BOOL:
        if not isinstance(value, bool):
            raise _invalid(setting, "must be on or off")
        return value
    if kind in (Type.INT, Type.FLOAT):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise _invalid(setting, "must be a whole number" if kind is Type.INT else "must be a number")
        if kind is Type.INT and int(value) != value:
            raise _invalid(setting, "must be a whole number")
        value = int(value) if kind is Type.INT else float(value)
        if setting.minimum is not None and value < setting.minimum:
            raise _invalid(setting, f"must be at least {_number(setting.minimum)}")
        if setting.maximum is not None and value > setting.maximum:
            raise _invalid(setting, f"must be at most {_number(setting.maximum)}")
        return value
    if kind is Type.CHOICE:
        if value not in setting.choices:
            raise _invalid(setting, f"must be one of {', '.join(setting.choices)}")
        return value
    if kind is Type.LIST:
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise _invalid(setting, "must be a list")
        items = [item.strip() for item in value if item.strip()]
        if not items and not setting.nullable:
            raise _invalid(setting, "needs at least one entry")
        return items
    if not isinstance(value, str):
        raise _invalid(setting, "must be text")
    text = value.strip()
    if kind is Type.SECRET:
        if not text:
            return None
        if len(text) > _MAX_SECRET or any(ord(character) < 32 for character in text):
            raise _invalid(setting, "is not a usable value")  # says nothing of what was typed
        return text
    if not text:
        if setting.nullable:
            return None
        raise _invalid(setting, "cannot be empty")
    if len(text) > _MAX_TEXT:
        raise _invalid(setting, f"cannot be longer than {_MAX_TEXT} characters")
    return text


def from_form(setting: Setting, form: Mapping[str, str]) -> tuple[bool, Any]:
    """What a page's form says for one setting: whether it said anything, and the value as typed, not yet checked.

    A box that is not ticked is not sent, so for an on/off setting silence means off. For anything else a missing
    field means the page did not offer it, and the setting is left alone. A secret left blank is left alone too.
    """
    key = setting.key
    if setting.type is Type.BOOL:
        return True, form.get(key) == "on"
    if setting.secret:
        if form.get(f"clear_{key}") == "on":
            return True, None
        raw = form.get(key, "")
        return (True, raw) if raw.strip() else (False, None)
    if key not in form:
        return False, None
    raw = form[key]
    if setting.type is Type.LIST:
        return True, [line for line in raw.replace(",", "\n").splitlines()]
    if setting.type in (Type.INT, Type.FLOAT):
        if not raw.strip():
            return True, None
        try:
            number = float(raw)
        except ValueError:
            raise _invalid(setting, "must be a whole number" if setting.type is Type.INT else "must be a number") \
                from None
        return True, number
    return True, raw


# --- changing -----------------------------------------------------------------------------------------------------


def _store(session: Session, acting: Acting, setting: Setting, old: Any, new: Any, when: datetime) -> None:
    row = session.get(SettingRow, setting.key)
    if new is None and setting.secret:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(SettingRow(key=setting.key, value=json.dumps(new), updated_at=when))
    else:
        row.value, row.updated_at = json.dumps(new), when
    session.flush()
    recording.record_settings_change(session, acting.actor, through=acting.through, setting=setting.key, old=old,
                                     new=new, secret=setting.secret, now=when)


def remember(session: Session, key: str, value: Any, now: datetime | None = None) -> None:
    """Keep one of the library's own notes (a hidden setting, such as when the last backup was made). It is not a
    household's choice, so it is not recorded in History."""
    setting = definition(key)
    if not setting.hidden:
        raise ValueError(f"{key} is a setting a household changes, not a note the library keeps")
    row = session.get(SettingRow, key)
    when = now or _now()
    if row is None:
        session.add(SettingRow(key=key, value=json.dumps(value), updated_at=when))
    else:
        row.value, row.updated_at = json.dumps(value), when
    session.flush()


def change(session: Session, acting: Acting, changes: Mapping[str, Any], now: datetime | None = None) -> list[str]:
    """Change settings to typed values. Admins only. All are checked first; none is written if one will not do.

    Returns the keys that actually changed: a value equal to what is already there is not a change and is not recorded.
    Order: each value is checked; then the checks that look at several together; then what a setting needs done first
    (a root's working folder); then everything is stored and recorded.
    """
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    when = now or _now()
    pending: list[tuple[Setting, Any, Any]] = []
    for key, raw in changes.items():
        setting = definition(key)
        new = validate(setting, raw)
        old = get(session, key)
        if new != old:
            if setting.check is not None and new is not None:
                setting.check(new)
            pending.append((setting, old, new))
    proposed = {setting.key: new for setting, _, new in pending}
    for validator in VALIDATORS:
        validator(session, proposed)
    for setting, _, new in pending:
        if setting.prepare is not None and new is not None:
            setting.prepare(new)
    for setting, old, new in pending:
        _store(session, acting, setting, old, new, when)
    return [setting.key for setting, _, _ in pending]


def apply_form(session: Session, acting: Acting, group: str, form: Mapping[str, str],
               now: datetime | None = None) -> list[str]:
    """Change the settings of one group from what its page posted. Returns the keys that changed."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    changes: dict[str, Any] = {}
    for setting in in_group(group):
        said, value = from_form(setting, form)
        if said:
            changes[setting.key] = value
    return change(session, acting, changes, now)


__all__ = ["View", "apply_form", "change", "from_form", "get", "group_views", "resolve_secret", "validate", "view"]
