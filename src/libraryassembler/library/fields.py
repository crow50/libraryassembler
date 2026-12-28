"""A member's edit of a media's field is a revision, it always wins, and it can be taken back (#135, spec rule 7).

Every field of a media keeps its history on the provenance spine: each value is an entity derived from the one it
replaced, and nothing is overwritten. The media's own columns hold the current value for the pages to read.

* **An edit** records a new value derived from the old one (``recording.record_metadata_edit``).
* **A revert** is a new activity that invalidates the current value, so the one before it is current again; it can be
  repeated until the field is back to the value the media was made with.
* **A provider's value** (``apply_provider_value``) is applied only to a field no member has set. This is #65's
  rule: the prototype's fetch overwrote a member's title and author, and kept no earlier value. A value a member typed
  stands, whether they typed it when they made the media or in an edit later; only a revert, or an edit of their own,
  moves it. A field a member left empty when they made the media is not theirs: a provider may fill it, but a
  field a member cleared by an edit stays cleared. (A member may overrule this call: it keeps a hand-typed title
  from being renamed by a provider.)

Services refuse before they write and never commit.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..members.service import Acting
from ..provenance import history, recording
from ..provenance.models import Activity, Derivation, Entity
from ..provenance.recording import Actor, NewEntity, Who
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, Through
from ..refusal import Refusal
from . import media as media_service
from . import merge
from .models import AUTHOR_SEPARATOR, Media
from .names import key_of

#: The fields a member can edit. Identifiers are not here: they only accumulate (``media.add_identifier``).
#: Facts that have no column of their own: their value is the newest value on the spine, whether a member typed it or
#: truth discovery chose it (#266). A member's value is never replaced by a provider's.
HELD = ("narrators", "publisher", "year", "language", "cover")
EDITABLE = ("title", "authors", "description", "wanted", *HELD)
#: The fields a provider can supply. Whether a media is wanted is the household's alone.
FROM_PROVIDERS = ("title", "authors", "description")


def _invalid(field: str, problem: str) -> Refusal:
    return Refusal("media_field_invalid", {"field": field, "problem": problem})


def clean(field: str, value: Any) -> Any:
    """``value`` as the field keeps it, or a ``Refusal`` (``media_field_invalid``, ``media_title_invalid``)."""
    if field == "title":
        return media_service.clean_title(value if isinstance(value, str) else "")
    if field == "authors":
        if value is not None and not isinstance(value, (str, list, tuple)):
            raise _invalid(field, "must be a list of names")
        return media_service.clean_authors(value)
    if field == "description":
        if value is not None and not isinstance(value, str):
            raise _invalid(field, "must be text")
        text = re.sub(r"[ \t]+\n", "\n", unicodedata.normalize("NFC", value or "")).strip()
        return text or None
    if field == "wanted":
        if not isinstance(value, bool):
            raise _invalid(field, "must be yes or no")
        return value
    if field == "narrators":
        if value is not None and not isinstance(value, (str, list, tuple)):
            raise _invalid(field, "must be a list of names")
        return media_service.clean_authors(value)
    if field in ("publisher", "language"):
        if value is not None and not isinstance(value, str):
            raise _invalid(field, "must be text")
        text = " ".join(unicodedata.normalize("NFC", value or "").split())
        if len(text) > (200 if field == "publisher" else 40):
            raise _invalid(field, "is too long")
        return text or None
    if field == "cover":
        if value is None or value == "":
            return None
        if not isinstance(value, str) or not re.fullmatch(r"embedded|provider|upload:[0-9a-f]{12}", value):
            raise _invalid(field, "must be embedded, provider or an upload")
        return value
    if field == "year":
        if value in (None, ""):
            return None
        try:
            year = int(str(value).strip())
        except ValueError:
            raise _invalid(field, "must be a year, such as 1984") from None
        if not 1000 <= year <= 2200:
            raise _invalid(field, "must be a year between 1000 and 2200")
        return year
    raise _invalid(field, "is not a field that can be edited")


def current(media: Media, field: str) -> Any:
    """The value a column field has now, in the form ``clean`` returns. A held field has none: ``value_of``."""
    return media.author_names if field == "authors" else getattr(media, field)


def value_of(session: Session, media: Media, field: str) -> Any:
    """The value a field has now, whichever kind of field it is (a held one is read from the spine)."""
    if field not in HELD:
        return current(media, field)
    latest = history.latest_value(session, media.id, field)
    value = (latest.attributes or {}).get("value") if latest is not None else None
    return value if value not in ("", None) else ([] if field == "narrators" else None)


def _set(media: Media, field: str, value: Any) -> None:
    if field in HELD:
        return  # no column: the value is the one recorded on the spine
    setattr(media, field, AUTHOR_SEPARATOR.join(value) if field == "authors" else value)
    if field == "title":
        media.title_key = key_of(value)


def put(media: Media, field: str, value: Any) -> None:
    """Set a field's current value on the media, already cleaned. The caller records who set it and why."""
    _set(media, field, value)


def edit(session: Session, acting: Acting, media_id: int, changes: Mapping[str, Any]) -> Media:
    """Change fields of a media. A field whose value does not change records nothing.

    Every value is checked before any is written, so a refusal changes nothing.
    """
    media = merge.get_open(session, media_id)
    cleaned = {field: clean(field, value) for field, value in changes.items()}
    for field, value in cleaned.items():
        if value == value_of(session, media, field):
            continue
        previous = history.latest_value(session, media.id, field)
        _set(media, field, value)
        session.flush()
        recording.record_metadata_edit(session, acting.actor, through=acting.through, media_id=media.id,
                                       field_name=field, value=value, previous=previous)
    return media


def _derived_from(session: Session, entity: Entity) -> Entity | None:
    return session.scalar(select(Entity).join(Derivation, Derivation.used_entity_id == Entity.id)
                          .where(Derivation.generated_entity_id == entity.id)
                          .order_by(Entity.created_at.desc(), Entity.id.desc()))


def revert(session: Session, acting: Acting, media_id: int, field: str) -> Media:
    """Take a field back to the value before its current one. Refused (``media_nothing_to_revert``) at the first.

    The current value is invalidated by a new activity and stays in History; the value before it is current again.
    """
    media = merge.get_open(session, media_id)
    if field not in EDITABLE:
        raise _invalid(field, "is not a field that can be edited")
    latest = history.latest_value(session, media.id, field)
    before = _derived_from(session, latest) if latest is not None else None
    if latest is None or (before is None and field not in HELD):
        raise Refusal("media_nothing_to_revert", {"field": field})
    undo, _ = recording.record(session, ActivityKind.UNDO, acting.actor, through=acting.through,
                               outcome=ActivityOutcome.SUCCEEDED, used=[latest])
    latest.invalidated_by_id = undo.id
    if latest.generated_by is not None:
        latest.generated_by.invalidated_by_id = undo.id
    if before is not None:
        _set(media, field, clean(field, before.attributes["value"]))
    session.flush()
    return media


def member_set(session: Session, media: Media, field: str) -> bool:
    """A member supplied the field's current value: typed it, or edited it, and has not reverted it.

    An empty value a member never typed (the media was made without a description) is nobody's choice; a value they
    cleared on purpose in an edit is.
    """
    origin = history.field_origin(session, media.id, field)
    if origin is None or origin.current.origin != "person":
        return False
    if value_of(session, media, field) not in (None, [], ""):
        return True
    activity = session.get(Activity, origin.current.activity_id)
    return activity is not None and activity.kind == ActivityKind.METADATA_EDIT.value


#: Who a provider's value is credited to when it is applied: the library's metadata component.
_METADATA = Actor.library("metadata")


def apply_provider_value(session: Session, media_id: int, field: str, value: Any, provider: Who) -> bool:
    """Apply a value a metadata provider returned, unless a member has set the field. ``True`` if it was applied.

    A field a member has set (typed when they made the media, or edited since, and not reverted) is left exactly as
    it is and nothing is recorded. A value that is the current one is not recorded again.
    """
    if field not in FROM_PROVIDERS:
        raise _invalid(field, "is not a field a provider can supply")
    media = merge.get_open(session, media_id)
    cleaned = clean(field, value)
    if member_set(session, media, field) or cleaned == current(media, field):
        return False
    previous = history.latest_value(session, media.id, field)
    _set(media, field, cleaned)
    session.flush()
    recording.record(
        session, ActivityKind.METADATA_FETCH, _METADATA, through=Through.BACKGROUND, outcome=ActivityOutcome.SUCCEEDED,
        used=[previous] if previous else [], services=[provider],
        generated=[NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}",
                             attributes={"field": field, "value": cleaned},
                             derived_from=[previous] if previous else [])])
    return True


__all__ = ["EDITABLE", "FROM_PROVIDERS", "apply_provider_value", "clean", "current", "edit", "member_set", "put",
           "revert"]
