"""The events a target can ask for (spec 4.13)."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Event(StrEnum):
    COPY_ORGANIZED = "copy_organized"
    REVIEW_NEEDED = "review_needed"
    NEEDS_ATTENTION = "needs_attention"
    CONNECTION_OFF = "connection_off"
    CONNECTION_BACK = "connection_back"
    FOLLOW_SUGGESTION = "follow_suggestion"
    GRAB_SENT = "grab_sent"
    COPY_RECYCLED = "copy_recycled"


@dataclass(frozen=True, slots=True)
class Info:
    label: str
    default: bool


INFO: dict[Event, Info] = {
    Event.COPY_ORGANIZED: Info("A copy was organized (upgrades included)", True),
    Event.REVIEW_NEEDED: Info("Something needs a look in review", True),
    Event.NEEDS_ATTENTION: Info("Something needs attention", True),
    Event.CONNECTION_OFF: Info("A connection was switched off", True),
    Event.CONNECTION_BACK: Info("A connection is back", True),
    Event.FOLLOW_SUGGESTION: Info("A follow has a suggestion", True),
    Event.GRAB_SENT: Info("A release was sent to a download client", False),
    Event.COPY_RECYCLED: Info("A copy was moved to the recycle area", False),
}

DEFAULTS: list[str] = [event.value for event, info in INFO.items() if info.default]
