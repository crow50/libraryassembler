"""The review queue (slice 6, #262, spec section 5): copies the library would not guess, decided by a person.

An item is **in review** when identification could not be sure (a near match, conflicting identifiers, weak evidence, a
bundle's unknown book, a name collision). Each stays in staging, never in the layout, until someone decides:

* **Confirm a candidate**: one of up to three records a metadata provider gave for what the file says. No candidate
  is preselected and nothing is confirmed in bulk (the #59 verdict).
* **Pick** a book the library already has, **enter** the book by hand, or **leave it unidentified** (it stays in
  staging; for a download that was the wrong book the release can be blocked and the next one searched for).

**The evidence is side by side**: what the file says, the parsed name, and for each candidate a cell for each field,
judged against the *file* (agrees, differs, the file says nothing), never candidate against candidate, with a "k of n
fields match the file" line and a warning for a candidate of the wrong kind.

**Every action checks the item's current state** and refuses a stale one (``review_item_resolved``): Back, a second tab,
two members. After a decision the page shows an undo line; undoing a confirmed copy takes it back out of the library as
any placement is taken back, and undoing "leave unidentified" returns the item to review.

The pages, the API and MCP all come through here.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import reasons
from ..library import media as media_service
from ..library import series as series_service
from ..library.kinds import MediaKind
from ..library.models import Media
from ..library.names import author_keys, key_of
from ..members.service import Acting
from ..metadata import service as metadata
from ..metadata.providers import ProviderUnavailable, Record
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import organize, undo
from .evidence import Evidence
from .models import Item, ItemState

#: How many provider candidates are shown for one item.
MAX_CANDIDATES = 3
#: How many open items one page holds (a window, so the household does not lose its place).
WINDOW = 25
#: Two lengths this close (as a fraction) are the same length.
LENGTH_TOLERANCE = 0.02

FIELDS = (("title", "Title"), ("authors", "Authors"), ("series", "Series"), ("position", "Place in series"),
          ("year", "Year"), ("narrators", "Narrator"), ("duration", "Length"), ("identifier", "ISBN or ASIN"))


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- the evidence, side by side -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cell:
    field: str
    label: str
    #: What the file says for this field, in words; ``None`` when it says nothing.
    file: str | None
    #: What the candidate says; ``None`` when it says nothing.
    candidate: str | None
    #: ``agrees``, ``differs`` or ``silent`` (the file says nothing, so there is nothing to judge against).
    judged: str


@dataclass(frozen=True, slots=True)
class Candidate:
    #: What a decision posts back: the record itself, so a confirm needs no memory of what was shown.
    token: str
    provider: str
    title: str
    authors: list[str]
    cells: list[Cell]
    matches: int
    total: int
    warning: str | None = None


@dataclass(slots=True)
class View:
    item: Item
    reason: str | None
    #: The file's claims, as ``(label, value)``; only those it makes.
    file: list[tuple[str, str]] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    #: Why there are no candidates, or fewer: a provider is down or off.
    note: str | None = None
    parts: list[str] = field(default_factory=list)
    open: bool = True
    #: The download this came from, if it came from one: a wrong book may block its release.
    grab_id: int | None = None
    #: For an item that matched a book the library already holds: that book, so the page can propose replacing it.
    held_media: Media | None = None


def _words(value: Any) -> str | None:
    if value in (None, "", []):
        return None
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value)


def _duration(seconds: int | None) -> str | None:
    return None if not seconds else f"{seconds // 3600}:{seconds % 3600 // 60:02d} h"


def _file_values(found: Evidence) -> dict[str, Any]:
    return {"title": found.title or found.name_title, "authors": found.authors, "series": found.series,
            "position": found.series_index, "year": found.year, "narrators": found.narrators,
            "duration": found.duration_seconds, "identifier": [*found.isbns, *found.asins]}


def _candidate_values(record: Record) -> dict[str, Any]:
    return {"title": record.title, "authors": record.authors, "series": record.series,
            "position": record.series_position, "year": record.year, "narrators": record.narrators,
            "duration": record.runtime_seconds, "identifier": [value for scheme, value in record.identifiers
                                                               if scheme in ("isbn", "asin")]}


def judge(name: str, file_value: Any, candidate_value: Any) -> str:
    """Whether a candidate's value for a field agrees with the file's: ``silent`` when the file says nothing."""
    if file_value in (None, "", []):
        return "silent"
    if candidate_value in (None, "", []):
        return "differs"
    if name in ("authors", "narrators"):
        return "agrees" if author_keys(file_value) == author_keys(candidate_value) else "differs"
    if name == "identifier":
        return "agrees" if set(file_value) & set(candidate_value) else "differs"
    if name in ("title", "series"):
        return "agrees" if key_of(str(file_value)) == key_of(str(candidate_value)) else "differs"
    if name == "duration":
        close = abs(file_value - candidate_value) <= LENGTH_TOLERANCE * max(file_value, candidate_value)
        return "agrees" if close else "differs"
    return "agrees" if file_value == candidate_value else "differs"


def _shown(name: str, value: Any) -> str | None:
    return _duration(value) if name == "duration" else _words(value)


def encode(record: Record) -> str:
    """A record as the text a decision posts back."""
    data = {"provider": record.provider, "title": record.title, "authors": record.authors,
            "identifiers": record.identifiers, "series": record.series, "series_position": record.series_position,
            "series_key": record.series_key, "year": record.year, "publisher": record.publisher,
            "narrators": record.narrators, "runtime_seconds": record.runtime_seconds}
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()


def decode(token: str) -> Record:
    """The record a token holds. ``Refusal`` (``review_candidate_invalid``) for anything that is not one."""
    try:
        data = json.loads(base64.urlsafe_b64decode((token or "").encode()))
        if len(token) > 8000 or not isinstance(data, dict) or not str(data.get("title", "")).strip():
            raise ValueError("no title")
        return Record(provider=str(data.get("provider") or "a provider"), title=str(data["title"]),
                      authors=[str(name) for name in data.get("authors") or []],
                      identifiers=[(str(scheme), str(value)) for scheme, value in data.get("identifiers") or []],
                      series=data.get("series") or None, series_position=data.get("series_position"),
                      series_key=data.get("series_key") or None, year=data.get("year"),
                      publisher=data.get("publisher") or None, narrators=[str(n) for n in data.get("narrators") or []],
                      runtime_seconds=data.get("runtime_seconds"))
    except (ValueError, TypeError, KeyError):
        raise Refusal("review_candidate_invalid", {}) from None


def _candidate(item: Item, found: Evidence, record: Record) -> Candidate:
    mine, theirs = _file_values(found), _candidate_values(record)
    cells = [Cell(name, label, _shown(name, mine[name]), _shown(name, theirs[name]),
                  judge(name, mine[name], theirs[name])) for name, label in FIELDS]
    said = [cell for cell in cells if cell.judged != "silent"]
    warning = None
    if item.kind == MediaKind.BOOK.value and (record.narrators or record.runtime_seconds):
        warning = "This looks like an audiobook, and the file is an ebook."
    return Candidate(encode(record), record.provider, record.title, record.authors, cells,
                     sum(1 for cell in said if cell.judged == "agrees"), len(said), warning)


# --- reading the queue -----------------------------------------------------------------------------------------------


def _item(session: Session, item_id: int) -> Item:
    statement = select(Item).where(Item.id == item_id).options(selectinload(Item.files), selectinload(Item.arrival))
    found = session.scalar(statement)
    if found is None:
        raise Refusal("review_item_not_found", {"item_id": item_id})
    return found


def _open(session: Session, item_id: int) -> Item:
    """The item, if it is still waiting for a decision; ``Refusal`` (``review_item_resolved``) if it is not."""
    found = _item(session, item_id)
    if found.state != ItemState.IN_REVIEW.value:
        raise Refusal("review_item_resolved", {"label": found.label, "state": found.state.replace("_", " ")})
    return found


@dataclass(frozen=True, slots=True)
class Rail:
    items: list[Item]
    total: int
    #: How many wait for each reason, for the filter.
    reasons: list[tuple[str, int]]


def waiting(session: Session, *, reason: str | None = None, after: int = 0, limit: int = WINDOW) -> Rail:
    """A window of the items in review, oldest first, from the one after ``after``; filtered by reason code."""
    base = select(Item).where(Item.state == ItemState.IN_REVIEW.value)
    if reason:
        base = base.where(Item.reason_code == reason)
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    items = list(session.scalars(base.where(Item.id > after).order_by(Item.id).limit(limit)
                                 .options(selectinload(Item.arrival))))
    counts = session.execute(select(Item.reason_code, func.count()).where(
        Item.state == ItemState.IN_REVIEW.value).group_by(Item.reason_code).order_by(Item.reason_code)).all()
    return Rail(items, total, [(code or "", count) for code, count in counts])


def next_open(session: Session, after: int = 0, reason: str | None = None) -> Item | None:
    """The next item waiting after ``after``, or the first when there is none after it."""
    for start in (after, 0):
        rail = waiting(session, reason=reason, after=start, limit=1)
        if rail.items:
            return rail.items[0]
    return None


def source_grab(session: Session, item: Item):
    from ..retrieval.models import Grab

    return session.scalar(select(Grab).where(Grab.arrival_id == item.arrival_id).order_by(Grab.id.desc()))


def view(session: Session, acting: Acting, item_id: int, *, text: str | None = None) -> View:
    """One item with its evidence and up to three candidates. ``text`` searches the providers for that text instead
    of asking about what the file says. A provider that is down is a note, not an error."""
    item = _item(session, item_id)
    found = Evidence.from_json(item.evidence or {})
    shown = View(item, reasons.sentence(item.reason_code, item.reason_details or {}) if item.reason_code else None,
                 open=item.state == ItemState.IN_REVIEW.value)
    values = _file_values(found)
    shown.file = [(label, _shown(name, values[name])) for name, label in FIELDS if values[name] not in (None, "", [])]
    shown.parts = [file.path for file in item.files if file.role == "part"]
    grab = source_grab(session, item)
    shown.grab_id = grab.id if grab is not None else None
    if item.reason_code == "review_held_media":
        shown.held_media = session.get(Media, (item.reason_details or {}).get("media_id") or 0)
    if not shown.open:
        return shown
    records: list[Record] = []
    try:
        records = _ask(session, acting, item, found, text)
    except ProviderUnavailable as outage:
        shown.note = f"{outage}"
    except Refusal as refusal:
        shown.note = refusal.detail
    shown.candidates = [_candidate(item, found, record) for record in records[:MAX_CANDIDATES]]
    if not shown.candidates and shown.note is None:
        shown.note = "No metadata service has a record for this. Search by hand, or enter the book yourself."
    return shown


def _ask(session: Session, acting: Acting, item: Item, found: Evidence, text: str | None) -> list[Record]:
    if text and text.strip():
        return list(metadata.find_works(session, acting, text).records)
    for isbn in found.isbns:
        got = metadata.find(session, acting, isbn=isbn).records
        if got:
            return list(got)
    for asin in found.asins:
        got = metadata.find(session, acting, asin=asin).records
        if got:
            return list(got)
    title = found.title or found.name_title or ""
    if not title:
        return []
    return list(metadata.find(session, acting, title=title, authors=" ".join(found.authors)).records)


# --- deciding -------------------------------------------------------------------------------------------------------


def _resolve(session: Session, acting: Acting, item: Item, media: Media, how: str) -> Item:
    """The item is this media: attach it, say so on the spine, and place it as any identified item is placed."""
    found = Evidence.from_json(item.evidence or {})
    for scheme, value in [("isbn", v) for v in found.isbns] + [("asin", v) for v in found.asins]:
        try:
            media_service.add_identifier(session, acting, media.id, scheme, value)
        except Refusal:
            continue  # another media holds it
    item.media_id, item.state = media.id, ItemState.IDENTIFIED.value
    item.reason_code = item.reason_details = None
    item.updated_at = _now()
    recording.record(session, ActivityKind.IDENTIFICATION, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED,
                     generated=[NewEntity(EntityKind.MEDIA, subject_id=str(media.id),
                                          attributes={"item": item.id, "how": how, "evidence": "review"})])
    session.flush()
    return organize.organize_item(session, acting, item)


def _media_for(session: Session, acting: Acting, item: Item, record: Record) -> Media:
    """The media a record names: one the library has (by an identifier, else by title and authors), else a new one."""
    from ..library.models import Identifier

    kind = MediaKind(item.kind)
    for scheme, value in record.identifiers:
        held = session.scalar(select(Media).join(Identifier).where(
            Identifier.scheme == scheme, Identifier.value == value, Media.kind == kind.value,
            Media.merged_into_id.is_(None)))
        if held is not None:
            return held
    wanted = author_keys(record.authors)
    same_title = select(Media).where(Media.kind == kind.value, Media.title_key == key_of(record.title),
                                     Media.merged_into_id.is_(None)).order_by(Media.id)
    for candidate in session.scalars(same_title):
        if wanted and author_keys(candidate.author_names) == wanted:
            return candidate
    held_ids = {(scheme, value) for scheme, value in record.identifiers if scheme in ("isbn", "asin", "openlibrary")}
    usable = []
    for scheme, value in held_ids:
        if session.scalar(select(Identifier.id).where(Identifier.scheme == scheme, Identifier.value == value)) is None:
            usable.append((scheme, value))
    made = media_service.create_media(session, acting, kind=kind.value, title=record.title, authors=record.authors,
                                      identifier_pairs=usable, wanted=False)
    if record.series:
        try:
            series_service.link(session, acting, made.id, record.series, position=record.series_position,
                                openlibrary_key=record.series_key)
        except Refusal:
            pass
    return made


def confirm(session: Session, acting: Acting, item_id: int, token: str) -> Item:
    """Confirm one candidate. Refuses before it writes: ``review_item_resolved``, ``review_candidate_invalid``."""
    item = _open(session, item_id)
    record = decode(token)
    return _resolve(session, acting, item, _media_for(session, acting, item, record), "confirmed")


def pick(session: Session, acting: Acting, item_id: int, media_id: int) -> Item:
    """This item is a book the library already has. Refuses a media of the other kind (``review_wrong_kind``)."""
    item = _open(session, item_id)
    media = media_service.get(session, media_id)
    if media.kind != item.kind or media.merged_into_id is not None:
        raise Refusal("review_wrong_kind", {"label": item.label, "title": media.title, "kind": item.kind})
    return _resolve(session, acting, item, media, "picked")


def replace(session: Session, acting: Acting, item_id: int, media_id: int | None = None) -> Item:
    """The item replaces the copies the library holds of the book it matched (#264): it is filed as that book, and when
    the new copy is organized the held copies go to the recycle area, where they can be restored. Refused, changing
    nothing, when this member may not remove a held copy (``recycle_admin_only``)."""
    from . import recycle

    item = _open(session, item_id)
    wanted = media_id or (item.reason_details or {}).get("media_id")
    media = media_service.get(session, wanted or 0)
    if media.kind != item.kind or media.merged_into_id is not None:
        raise Refusal("review_wrong_kind", {"label": item.label, "title": media.title, "kind": item.kind})
    held = [copy for copy in media.copies if copy.state == "organized"]
    for copy in held:
        if not recycle.may_remove(session, acting, copy):
            raise Refusal("recycle_admin_only", {"action": "Replacing this copy"})
    older = [copy.id for copy in held]
    done = _resolve(session, acting, item, media, "replaced")
    if done.state == ItemState.ORGANIZED.value and done.copy_id not in older:
        for copy_id in older:
            try:
                recycle.remove_copy(session, acting, copy_id)
            except Refusal:
                continue  # taken out already
    return done


def enter(session: Session, acting: Acting, item_id: int, title: str, authors: Any) -> Item:
    """The book, entered by hand: found in the library if it is there, else made."""
    item = _open(session, item_id)
    cleaned = media_service.clean_title(title)
    record = Record(provider="You", title=cleaned, authors=media_service.clean_authors(authors))
    return _resolve(session, acting, item, _media_for(session, acting, item, record), "entered")


def leave(session: Session, acting: Acting, item_id: int, *, block_release: bool = False) -> Item:
    """Leave the item unidentified: it stays in staging and leaves the queue. For a download that was the wrong book,
    ``block_release`` blocklists its release and searches for the next one."""
    from ..retrieval import grabs

    item = _open(session, item_id)
    grab = source_grab(session, item)
    item.state = ItemState.UNIDENTIFIED.value
    item.updated_at = _now()
    session.flush()
    recording.record(session, ActivityKind.ITEM_TRANSITION, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED,
                     generated=[NewEntity(EntityKind.MEDIA, subject_id="item:%d" % item.id,
                                          attributes={"item": item.id, "to": "unidentified"})])
    if block_release and grab is not None:
        try:
            grabs.mark_failed(session, acting, grab.id, note="Not the book it was meant to be.")
        except Refusal:
            pass  # it was over already
    return item


def undo_decision(session: Session, acting: Acting, item_id: int) -> Item:
    """Take a decision back: a placed copy is taken out of the library as any placement is, and "leave unidentified"
    returns the item to review. Refused (``review_nothing_to_undo``) for any other state."""
    item = _item(session, item_id)
    if item.state == ItemState.UNIDENTIFIED.value:
        item.state = ItemState.IN_REVIEW.value
        item.reason_code = "review_undone"
        item.reason_details = reasons.record("review_undone", reasons.Outcome.IN_REVIEW, {"label": item.label})
        item.updated_at = _now()
        session.flush()
        return item
    if item.state == ItemState.ORGANIZED.value and item.copy_id:
        return undo.undo_copy(session, acting, item.copy_id)
    raise Refusal("review_nothing_to_undo", {"label": item.label})


def can_undo(session: Session, item_id: int | None) -> bool:
    """Whether a decision just made on this item can be taken back."""
    if not item_id:
        return False
    try:
        return _item(session, item_id).state in (ItemState.ORGANIZED.value, ItemState.UNIDENTIFIED.value)
    except Refusal:
        return False


@dataclass(slots=True)
class Page:
    """Everything the Review page draws for one item."""

    rail: Rail
    shown: View
    #: A decision just made: its item id, and whether it can be taken back.
    decided: int | None
    undoable: bool
    #: Library books the item could be, from a search of the library.
    library: list


def page(session: Session, acting: Acting, item_id: int, *, reason: str | None = None, text: str | None = None,
         lib: str = "", decided: int | None = None) -> Page:
    from ..library import browse

    shown = view(session, acting, item_id, text=text)
    rail = waiting(session, reason=reason, after=max(0, item_id - 1))
    undoable = can_undo(session, decided)
    library = browse.browse(session, shown.item.kind, query=lib).rows[:10] if lib.strip() else []
    return Page(rail, shown, decided, undoable, library)


def counts(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Item).where(Item.state == ItemState.IN_REVIEW.value)) or 0


__all__ = ["Cell", "Candidate", "FIELDS", "MAX_CANDIDATES", "Page", "Rail", "View", "WINDOW", "can_undo", "confirm",
           "counts", "decode", "encode", "enter", "judge", "leave", "next_open", "page", "pick", "source_grab",
           "undo_decision", "view", "waiting"]
