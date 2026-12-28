"""What the media page shows: the fields with where each came from, the series, the copies and the History (#137).

Everything is read from the media's own records and the provenance spine, in words a person reads, so the page and
the API can show the same thing and the template only lays it out.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from markupsafe import Markup
from sqlalchemy.orm import Session

from ..api.schemas import PageParams
from ..provenance.wording import describe as describe_activity
from ..provenance.history import HistoryItem, ValueStep, field_origin, media_history
from ..timefmt import time_element
from ..truth import chosen as chosen_values
from . import fields as fields_service
from . import media as media_service
from .models import Media, SeriesMembership

#: The history items on the media page; the rest is on the admin's History page (a later ticket).
HISTORY_LIMIT = 20

LABELS = {"title": "Title", "authors": "Authors", "description": "Description", "wanted": "Wanted",
          "narrators": "Narrators", "publisher": "Publisher", "year": "Published", "language": "Language",
          "cover": "Cover"}


def _moment(moment: datetime) -> Markup:
    return time_element(moment)


def origin_text(step: ValueStep) -> Markup:
    """"Typed by Sam, through key agent-laptop, 2026-12-24 09:30 UTC": where a value came from, in words."""
    when = _moment(step.recorded_at)
    if step.origin == "person" and step.source is not None:
        via = f", through key {step.key.name}" if step.key else ""
        return Markup("by {}{}, {}").format(step.source.label, via, when)
    if step.origin == "provider" and step.source is not None:
        return Markup("from {}, {}").format(step.source.name, when)
    if step.origin == "file":
        return Markup("read from the file, {}").format(when)
    return Markup("chosen by the library, {}").format(when)


@dataclass(frozen=True, slots=True)
class FieldView:
    name: str
    label: str
    value: object
    #: Where the value came from, or ``None`` if it was never recorded.
    origin: str | None
    #: The value before this one is kept, so the field can be taken back to it.
    can_revert: bool
    earlier: list[tuple[str, str]]  # (value shown, origin) of the values it replaced, newest first


@dataclass(frozen=True, slots=True)
class HistoryLine:
    kind: str
    by: str
    when: Markup
    through: str
    outcome: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class Alternative:
    """A value another source claimed, or the one that waits, with what a "Use this" button posts."""

    text: str
    sources: str
    form_value: str


@dataclass(frozen=True, slots=True)
class ChosenView:
    """What truth discovery decided about a field, in words (#181, ADR 0008)."""

    field: str
    label: str
    #: The value in force, for fields that have no column of their own.
    text: str
    why: str
    disputed: bool
    #: The runner-up of a close contest: a member may pick it, which is their edit.
    alternative: Alternative | None
    #: A winner not applied because the copies are filed under the current name.
    waiting: Alternative | None
    waiting_text: str
    #: The field is a column a member can set (the others are only reported).
    can_use: bool


@dataclass(frozen=True, slots=True)
class Detail:
    media: Media
    #: What was chosen, by field name; only fields the library has chosen or has a winner waiting for.
    chosen: dict[str, ChosenView]
    #: The chosen fields that have no column of their own: narrators, publisher, year, length.
    also: list[ChosenView]
    fields: list[FieldView]
    #: The facts a member can set that have no column: narrators, publisher, year, language (#266).
    details: list[FieldView]
    series: list[SeriesMembership]
    history: list[HistoryLine]
    more_history: bool


def _shown(value: object) -> str:
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "(none)"
    if value is None or value == "":
        return "(none)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _field(session: Session, media: Media, name: str) -> FieldView:
    origin = field_origin(session, media.id, name)
    current = fields_service.value_of(session, media, name)
    if origin is None:
        return FieldView(name, LABELS[name], current, None, False, [])
    return FieldView(name, LABELS[name], current, origin_text(origin.current),
                     bool(origin.derived_from) or name in fields_service.HELD,
                     [(_shown(step.value), origin_text(step)) for step in origin.derived_from])


def _line(item: HistoryItem) -> HistoryLine:
    return HistoryLine(describe_activity(item.kind), item.by, _moment(item.started_at), item.through,
                       item.outcome, item.reason)


def _alternative(name: str, found: chosen_values.Alternative | None) -> Alternative | None:
    if found is None:
        return None
    return Alternative(chosen_values.shown(name, found.value), ", ".join(found.sources),
                       chosen_values.form_value(name, found.value))


def _view(item: chosen_values.Chosen) -> ChosenView:
    return ChosenView(item.field, item.label, chosen_values.shown(item.field, item.value), chosen_values.why(item),
                      item.disputed, _alternative(item.field, item.runner_up) if item.disputed else None,
                      _alternative(item.field, item.waiting), chosen_values.waiting_text(item) if item.waiting else "",
                      item.field in chosen_values.EDITABLE)


def detail(session: Session, media_id: int) -> Detail:
    """Everything the media page needs. Refuses with ``media_not_found`` when there is no such media."""
    media = media_service.get(session, media_id)
    page = media_history(session, media.id, PageParams(limit=HISTORY_LIMIT))
    ordered = sorted(media.series_memberships, key=lambda entry: (not entry.is_primary, entry.series.name.casefold()))
    views = [_view(item) for item in chosen_values.all_of(session, media.id)]
    return Detail(media, {view.field: view for view in views},
                  [view for view in views if view.field in chosen_values.HELD_ALONE
                   and view.field not in fields_service.HELD and view.text != "(none)"],
                  [_field(session, media, name) for name in ("title", "authors", "description", "wanted")],
                  [_field(session, media, name) for name in fields_service.HELD],
                  ordered, [_line(item) for item in page.items], page.next_cursor is not None)


def form_values(session: Session, media: Media) -> dict[str, str]:
    """The edit form's starting values."""
    narrators = fields_service.value_of(session, media, "narrators")
    year = fields_service.value_of(session, media, "year")
    publisher = fields_service.value_of(session, media, "publisher")
    language = fields_service.value_of(session, media, "language")
    return {"title": media.title, "authors": "\n".join(media.author_names), "description": media.description or "",
            "narrators": "\n".join(narrators or []), "publisher": publisher or "",
            "year": "" if year is None else str(year), "language": language or ""}


__all__ = ["Alternative", "ChosenView", "Detail", "FieldView", "HISTORY_LIMIT", "HistoryLine", "detail", "form_values",
           "origin_text"]
