"""What truth discovery decided about a media, read back for the media page and the API (#181, ADR 0003's amendment).

A chosen value names the records that supported it, the runner-up and its sources, and whether the contest was close;
all of it is stored when the value is chosen, so reading it is a read, not a recomputation. Nothing here writes: only
``provenance.recording`` writes to the spine.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from ..provenance import history

#: The fields held only by their chosen value, which a member cannot edit.
HELD_ALONE = ("narrators", "publisher", "year", "runtime_seconds", "series")
#: The fields a member can set from a disputed or waiting value: they are columns of a media.
EDITABLE = ("title", "authors", "description")
LABELS = {"title": "Title", "authors": "Authors", "description": "Description", "narrators": "Narrators",
          "publisher": "Publisher", "year": "Published", "runtime_seconds": "Length", "series": "Series"}


@dataclass(frozen=True, slots=True)
class Alternative:
    """A value some sources claimed and the library did not choose, or has not applied yet."""

    value: Any
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Chosen:
    field: str
    #: The chosen value now in force; ``None`` when only a waiting value exists.
    value: Any
    sources: tuple[str, ...] = ()
    #: The records it was read from: ``provider_record:12`` or ``item:5``.
    supported_by: tuple[str, ...] = ()
    disputed: bool = False
    runner_up: Alternative | None = None
    #: A winner that would rename filed copies, so it was not applied (ADR 0008).
    waiting: Alternative | None = None

    @property
    def label(self) -> str:
        return LABELS[self.field]


def of(session: Session, media_id: int, name: str) -> Chosen | None:
    """What was chosen for one field, or ``None`` if the library has chosen nothing for it."""
    latest = history.latest_value(session, media_id, name)
    attributes = (latest.attributes or {}) if latest is not None else {}
    chosen = bool(attributes.get("chosen"))
    waiting = history.waiting_value(session, media_id, name)
    if not chosen and waiting is None:
        return None
    runner = attributes.get("runner_up") if chosen else None
    held = (waiting.attributes or {}) if waiting is not None else {}
    return Chosen(
        name, attributes.get("value") if chosen else None,
        tuple(attributes.get("sources", ())) if chosen else (),
        tuple(attributes.get("supported_by", ())) if chosen else (),
        bool(attributes.get("disputed")) if chosen else False,
        Alternative(runner["value"], tuple(runner["sources"])) if runner else None,
        Alternative(held["value"], tuple(held.get("sources", ()))) if waiting is not None else None)


def all_of(session: Session, media_id: int) -> list[Chosen]:
    """Everything chosen for a media, in the order of the page: title, authors, description, then the rest."""
    found = (of(session, media_id, name) for name in (*EDITABLE, *HELD_ALONE))
    return [item for item in found if item is not None]


def shown(name: str, value: Any) -> str:
    """A chosen value in words."""
    if value in (None, "", []):
        return "(none)"
    if name == "runtime_seconds":
        return f"{int(value) // 3600}:{int(value) % 3600 // 60:02d} h"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if isinstance(value, dict):  # a series and its place
        place = value.get("position")
        return f"{value.get('name')}" + (f" #{place:g}" if place not in (None, "") else "")
    return str(value)


def form_value(name: str, value: Any) -> str:
    """A value as the edit form takes it: authors one to a line."""
    return "\n".join(str(item) for item in value) if isinstance(value, list) else str(value)


def _names(sources: tuple[str, ...]) -> str:
    if len(sources) <= 1:
        return "".join(sources)
    return ", ".join(sources[:-1]) + " and " + sources[-1]


def why(item: Chosen) -> str:
    """Why the value won, in a sentence ("" when only a waiting value exists)."""
    if item.value is None or not item.sources:
        return ""
    if item.runner_up is None:
        return f"Chosen from {_names(item.sources)}; no other source disagrees."
    said = shown(item.field, item.runner_up.value)
    return f"Chosen from {_names(item.sources)}. {_names(item.runner_up.sources)} said “{said}” instead."


def waiting_text(item: Chosen) -> str:
    """What a waiting value is, and why it has not been applied."""
    held = item.waiting
    return (f"{_names(held.sources)} prefer{'s' if len(held.sources) == 1 else ''} “{shown(item.field, held.value)}”. "
            "It waits because this media's files are already filed under the current name; "
            "use it yourself to change it.")


__all__ = ["Alternative", "Chosen", "EDITABLE", "HELD_ALONE", "LABELS", "all_of", "form_value", "of", "shown",
           "waiting_text", "why"]
