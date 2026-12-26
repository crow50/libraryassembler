"""Media: make one, name it, find it, list it (spec 3 and 4.5, #134).

A media is made by hand or through the API with a kind, a title and authors and, if the person has them, identifiers.
Everything it is made with is recorded on the provenance spine in the same transaction (who made it, how, and the
first value of each field), so History can say where a title came from from the first minute. A media exists before
any copy of it does, and making one never refuses for lack of a root: wanting is not organizing.

Services refuse before they write (``refusal.py``) and never commit: the request's session does.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..api.paging import paginate
from ..api.schemas import PageParams
from ..members.service import Acting
from ..provenance import history, recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import identifiers
from .names import key_of
from .kinds import MediaKind
from .models import AUTHOR_SEPARATOR, TITLE_LENGTH, Identifier, Media


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- cleaning what a person typed ----------------------------------------------------------------------------------


def clean_title(title: str) -> str:
    """A title as one line of NFC text with the space around it gone, or ``Refusal`` (``media_title_invalid``)."""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", title or "")).strip()
    if not text:
        raise Refusal("media_title_invalid", {"problem": "cannot be empty"})
    if len(text) > TITLE_LENGTH:
        raise Refusal("media_title_invalid", {"problem": f"cannot be longer than {TITLE_LENGTH} characters"})
    return text


def clean_authors(authors: str | Iterable[str] | None) -> list[str]:
    """Author names, one by one: a text is split on semicolons and line breaks; blanks and repeats are dropped."""
    items = [authors] if isinstance(authors, str) else list(authors or [])
    parts = [piece for item in items for piece in re.split(r"[;\n]", str(item))]
    names: list[str] = []
    seen: set[str] = set()
    for part in parts:
        name = re.sub(r"\s+", " ", unicodedata.normalize("NFC", part)).strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return names


def clean_kind(kind: str) -> MediaKind:
    try:
        return MediaKind(str(kind).strip().lower())
    except ValueError:
        raise Refusal("media_kind_invalid", {"kind": str(kind)[:30] or "(blank)"}) from None


def identifier_pairs(**given: str | None) -> list[tuple[str, str]]:
    """The ``(scheme, value)`` pairs of the identifiers a form filled in; a blank one is not given."""
    return [(scheme, value) for scheme, value in given.items() if value and value.strip()]


# --- reads ---------------------------------------------------------------------------------------------------------


def get(session: Session, media_id: int) -> Media:
    """The media with this id, or ``Refusal`` (``media_not_found``)."""
    media = session.get(Media, media_id)
    if media is None:
        raise Refusal("media_not_found", {"media_id": media_id})
    return media


def _open(session: Session, media_id: int) -> Media:
    """The media, or ``Refusal`` if there is none or it was merged into another (``media_merged``)."""
    from . import merge

    return merge.get_open(session, media_id)


def find_by_identifier(session: Session, scheme: str, value: str) -> Media | None:
    """The media an identifier names, or ``None``. The value may be typed any way the scheme allows."""
    scheme, value = identifiers.normalise(scheme, value)
    return session.scalar(select(Media).join(Identifier).where(Identifier.scheme == scheme, Identifier.value == value))


@dataclass(frozen=True, slots=True)
class MediaPage:
    items: list[Media]
    next_cursor: str | None


def list_media(session: Session, *, kind: str | None = None, params: PageParams | None = None) -> MediaPage:
    """Media in the order they were made, one page of them, optionally of one kind."""
    statement = select(Media.id).where(Media.merged_into_id.is_(None))
    if kind:
        statement = statement.where(Media.kind == clean_kind(kind).value)
    rows, cursor = paginate(session, statement, [Media.id], params or PageParams())
    ids = [row.id for row in rows]
    loaded = {media.id: media for media in session.scalars(
        select(Media).where(Media.id.in_(ids)).options(selectinload(Media.identifiers), selectinload(Media.copies)))}
    return MediaPage([loaded[media_id] for media_id in ids], cursor)


# --- writes --------------------------------------------------------------------------------------------------------


def _holder_refusal(media: Media, scheme: str, value: str) -> Refusal:
    return Refusal("identifier_held", {"scheme": scheme, "value": value, "media_id": media.id, "title": media.title})


def _check_identifiers(session: Session, pairs: Iterable[tuple[str, str]], *,
                       own: Media | None = None) -> list[tuple[str, str]]:
    """The identifiers in normal form, repeats dropped; refuses one that is invalid or names another media."""
    checked: list[tuple[str, str]] = []
    for scheme, value in pairs:
        pair = identifiers.normalise(scheme, value)
        if pair in checked:
            continue
        scheme, value = pair
        holder = session.scalar(
            select(Media).join(Identifier).where(Identifier.scheme == scheme, Identifier.value == value))
        if holder is not None and (own is None or holder.id != own.id):
            raise _holder_refusal(holder, *pair)
        checked.append(pair)
    return checked


def _identifier_values(media: Media) -> list[str]:
    return [f"{identifier.scheme}:{identifier.value}" for identifier in media.identifiers]


def create_media(session: Session, acting: Acting, *, kind: str, title: str, authors: str | Sequence[str] | None = None,
                 description: str | None = None, identifier_pairs: Iterable[tuple[str, str]] = (),
                 wanted: bool = False, work: str | None = None) -> Media:
    """Make a media and record who made it and the first value of each field it was made with.

    Refuses (``media_kind_invalid``, ``media_title_invalid``, ``identifier_invalid``, ``identifier_held``) before it
    writes anything. A media made this way is ``unverified`` until a provider has looked at it.
    """
    chosen = clean_kind(kind)
    clean = clean_title(title)
    names = clean_authors(authors)
    note = (description or "").strip() or None
    pairs = _check_identifiers(session, identifier_pairs)
    now = _now()
    media = Media(kind=chosen.value, title=clean, title_key=key_of(clean), authors=AUTHOR_SEPARATOR.join(names),
                  description=note, wanted=bool(wanted), unverified=True, created_at=now,
                  work=(work or "").strip() or None)
    session.add(media)
    session.flush()
    for scheme, value in pairs:
        session.add(Identifier(media_id=media.id, scheme=scheme, value=value, created_at=now))
    session.flush()
    session.refresh(media)
    subject = f"media:{media.id}"
    values = {"title": clean, "authors": names, "description": note, "wanted": bool(wanted),
              "identifiers": _identifier_values(media)}
    facts = {"kind": chosen.value, "title": clean, **({"work": media.work} if media.work else {})}
    recording.record(
        session, ActivityKind.MEDIA_ADDED, acting.actor, through=acting.through, outcome=ActivityOutcome.SUCCEEDED,
        generated=[NewEntity(EntityKind.MEDIA, subject_id=str(media.id), attributes=facts)]
        + [NewEntity(EntityKind.FIELD_VALUE, subject_id=subject, attributes={"field": field, "value": value})
           for field, value in values.items()],
        now=now)
    return media


def add_identifier(session: Session, acting: Acting, media_id: int, scheme: str, value: str) -> Media:
    """Name a media one more way. Adding one it already has changes nothing; one another media has is refused."""
    media = _open(session, media_id)
    [pair] = _check_identifiers(session, [(scheme, value)], own=media)
    if pair in {(identifier.scheme, identifier.value) for identifier in media.identifiers}:
        return media
    previous = history.latest_value(session, media.id, "identifiers")
    session.add(Identifier(media_id=media.id, scheme=pair[0], value=pair[1], created_at=_now()))
    session.flush()
    session.refresh(media)
    recording.record(
        session, ActivityKind.IDENTIFIER_ADDED, acting.actor, through=acting.through,
        outcome=ActivityOutcome.SUCCEEDED, used=[previous] if previous else [],
        generated=[NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}",
                             attributes={"field": "identifiers", "value": _identifier_values(media)},
                             derived_from=[previous] if previous else [])])
    return media


def add_identifiers(session: Session, acting: Acting, media_id: int,
                    pairs: Iterable[tuple[str, str]]) -> tuple[Media, list[tuple[str, str]]]:
    """Name a media several more ways at once, as **one** event in History (a provider can list dozens of ISBNs).

    Returns the media and the identifiers that were added. One that is not valid, that the media already has, or that
    another media holds is skipped, not refused: this is for what a provider volunteered, not for what a member typed.
    """
    media = _open(session, media_id)
    have = {(item.scheme, item.value) for item in media.identifiers}
    added: list[tuple[str, str]] = []
    for scheme, value in pairs:
        try:
            pair = identifiers.normalise(scheme, value)
        except Refusal:
            continue
        if pair in have or pair in added or session.scalar(
                select(Media).join(Identifier).where(Identifier.scheme == pair[0],
                                                     Identifier.value == pair[1])):
            continue
        added.append(pair)
    if not added:
        return media, []
    previous = history.latest_value(session, media.id, "identifiers")
    now = _now()
    for scheme, value in added:
        session.add(Identifier(media_id=media.id, scheme=scheme, value=value, created_at=now))
    session.flush()
    session.refresh(media)
    recording.record(
        session, ActivityKind.IDENTIFIER_ADDED, acting.actor, through=acting.through,
        outcome=ActivityOutcome.SUCCEEDED, used=[previous] if previous else [],
        generated=[NewEntity(EntityKind.FIELD_VALUE, subject_id=f"media:{media.id}",
                             attributes={"field": "identifiers", "value": _identifier_values(media),
                                         "added": [f"{scheme}:{value}" for scheme, value in added]},
                             derived_from=[previous] if previous else [])])
    return media, added


__all__ = ["MediaPage", "add_identifier", "add_identifiers", "clean_authors", "clean_kind", "clean_title",
           "create_media", "find_by_identifier", "get", "identifier_pairs", "list_media"]
