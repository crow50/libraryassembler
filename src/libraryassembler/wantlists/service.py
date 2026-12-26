"""Making a want list, and reading one (spec 4.7, #215).

Any member may make and read lists. Making one reads every line or row (``parse``), keeps each as an entry in order, and
puts the ones that could not be read straight in the Unparseable bucket with the reason; the rest wait to be matched
(``pending``). Services refuse before they write and never commit.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..api.paging import paginate
from ..api.schemas import PageParams
from ..library import media as media_service
from ..library.models import AUTHOR_SEPARATOR
from ..metadata.providers import Record
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from . import parse
from .models import Bucket, EntryState, ListState, WantList, WantListEntry


def _now() -> datetime:
    return datetime.now(timezone.utc)


def get(session: Session, list_id: int) -> WantList:
    found = session.get(WantList, list_id)
    if found is None:
        raise Refusal("wantlist_not_found", {"list_id": list_id})
    return found


def lists(session: Session) -> list[WantList]:
    """Every list, newest first."""
    return list(session.scalars(select(WantList).order_by(WantList.id.desc())))


def counts(session: Session, list_id: int) -> dict[str, int]:
    """How many entries are in each bucket, every bucket named (a bucket with none says 0)."""
    session.flush()
    found = dict(session.execute(select(WantListEntry.bucket, func.count(WantListEntry.id))
                                 .where(WantListEntry.list_id == list_id).group_by(WantListEntry.bucket)).all())
    return {bucket.value: found.get(bucket.value, 0) for bucket in Bucket}


def entries(session: Session, list_id: int, *, bucket: str | None = None, params: PageParams | None = None
            ) -> tuple[list[WantListEntry], str | None]:
    """One page of a list's entries in list order, optionally those in one bucket."""
    session.flush()
    statement = select(WantListEntry.id, WantListEntry.position).where(WantListEntry.list_id == list_id)
    if bucket:
        statement = statement.where(WantListEntry.bucket == bucket)
    rows, cursor = paginate(session, statement, [WantListEntry.position, WantListEntry.id], params or PageParams())
    ids = [row.id for row in rows]
    found = {entry.id: entry for entry in session.scalars(select(WantListEntry).where(WantListEntry.id.in_(ids)))}
    return [found[entry_id] for entry_id in ids], cursor


def open_count(session: Session, list_id: int) -> int:
    """Entries still waiting for something: matching, a confirmation, the queue or a person."""
    session.flush()
    return session.scalar(select(func.count(WantListEntry.id)).where(
        WantListEntry.list_id == list_id,
        WantListEntry.state.in_([EntryState.OPEN.value, EntryState.QUEUED.value]))) or 0


def _make(session: Session, acting: Acting, kind: str, source: str, name: str | None, parsed: Sequence[parse.Parsed]
          ) -> WantList:
    chosen = media_service.clean_kind(kind)
    now = _now()
    who = acting.actor.responsible.name
    made = WantList(name=(name or "").strip()[:200] or "", kind=chosen.value, source=source,
                    state=ListState.MATCHING.value, created_by=who, created_at=now, updated_at=now)
    session.add(made)
    session.flush()
    if not made.name:
        made.name = f"{chosen.label} list {made.id}"
    for position, item in enumerate(parsed, start=1):
        unreadable = item.problem is not None
        entry = WantListEntry(
            list_id=made.id, position=position, raw=item.raw[:2000], title=item.title,
            authors=AUTHOR_SEPARATOR.join(item.authors), isbn=item.isbn, asin=item.asin,
            bucket=Bucket.UNPARSEABLE.value if unreadable else Bucket.PENDING.value, state=EntryState.OPEN.value,
            candidates=[], reason_code="want_entry_unreadable" if unreadable else None,
            reason_details={"problem": item.problem} if unreadable else None,
            alternative={"title": item.alternative[0], "authors": list(item.alternative[1])}
            if item.alternative else None, updated_at=now)
        session.add(entry)
    session.flush()
    if not any(item.problem is None for item in parsed):
        made.state = ListState.REVIEW.value
    recording.record(session, ActivityKind.WANTLIST, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=now,
                     generated=[NewEntity(EntityKind.WANTLIST, subject_id=str(made.id),
                                          attributes={"step": "created", "kind": made.kind, "source": source,
                                                      "entries": len(parsed)})])
    return made


def create_from_text(session: Session, acting: Acting, kind: str, text: str, name: str | None = None) -> WantList:
    """A list from pasted lines. Refuses (``wantlist_empty``, ``wantlist_too_big``, ``media_kind_invalid``)."""
    media_service.clean_kind(kind)
    return _make(session, acting, kind, "paste", name, parse.parse_lines(text))


def create_from_csv(session: Session, acting: Acting, kind: str, data: str | bytes, roles: Sequence[str] | None = None,
                    name: str | None = None) -> WantList:
    """A list from a CSV. ``roles`` is one role per column (``parse.ROLES``); left out, it is guessed from the headers.
    Refuses (``wantlist_csv_unreadable``, ``wantlist_csv_mapping``, ``wantlist_too_big``)."""
    media_service.clean_kind(kind)
    table = parse.read_csv(data)
    chosen = list(roles) if roles is not None else parse.guess_mapping(table.headers)
    return _make(session, acting, kind, "csv", name, parse.from_csv(table, chosen))


def create_from_records(session: Session, acting: Acting, kind: str, records: Sequence[Record], name: str,
                        source: str = "series", **facts) -> WantList:
    """A list whose every entry is already a match: the works a person picked (a whole series, #232). Nothing is wanted
    until it is confirmed (``queue.confirm``), and the queue then wants them in this order."""
    chosen = media_service.clean_kind(kind)
    now = _now()
    who = acting.actor.responsible.name
    made = WantList(name=name.strip()[:200], kind=chosen.value, source=source, state=ListState.REVIEW.value,
                    created_by=who, created_at=now, updated_at=now)
    session.add(made)
    session.flush()
    for position, record in enumerate(records, start=1):
        session.add(WantListEntry(
            list_id=made.id, position=position, raw=record.title[:2000], title=record.title,
            authors=AUTHOR_SEPARATOR.join(record.authors), bucket=Bucket.MATCHED.value, state=EntryState.OPEN.value,
            candidates=[record.to_json()], updated_at=now))
    session.flush()
    recording.record(session, ActivityKind.WANTLIST, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=now,
                     generated=[NewEntity(EntityKind.WANTLIST, subject_id=str(made.id),
                                          attributes={"step": "created", "kind": made.kind, "source": source,
                                                      "entries": len(records), **facts})])
    return made


@dataclass(frozen=True, slots=True)
class Summary:
    """A list as a page or the API shows it: where it stands, the buckets, and how far it has got."""

    want_list: WantList
    counts: dict[str, int]
    total: int
    #: Entries looked at (not pending), so a page can say "matched 40 of 120" while the worker is at it.
    looked_at: int
    #: Matched entries a confirmation would queue now.
    confirmable: int
    queued: int
    open: int


def summary(session: Session, list_id: int) -> Summary:
    want_list = get(session, list_id)
    found = counts(session, list_id)
    total = sum(found.values())
    confirmable = session.scalar(select(func.count(WantListEntry.id)).where(
        WantListEntry.list_id == list_id, WantListEntry.bucket == Bucket.MATCHED.value,
        WantListEntry.state == EntryState.OPEN.value)) or 0
    queued = session.scalar(select(func.count(WantListEntry.id)).where(
        WantListEntry.list_id == list_id, WantListEntry.state == EntryState.QUEUED.value)) or 0
    return Summary(want_list, found, total, total - found[Bucket.PENDING.value], confirmable, queued,
                   open_count(session, list_id))


#: How an entry reads on a page: the bucket's title, in the order the spec names them.
BUCKET_ORDER = (Bucket.MATCHED, Bucket.HELD, Bucket.WANTED, Bucket.AMBIGUOUS, Bucket.UNMATCHED, Bucket.UNVERIFIABLE,
                Bucket.UNPARSEABLE, Bucket.PENDING)
BUCKET_TITLES = {
    "matched": "Matched", "held": "Already held", "wanted": "Already wanted", "ambiguous": "Ambiguous",
    "unmatched": "Unmatched", "unverifiable": "Unverifiable", "unparseable": "Unparseable",
    "pending": "Waiting to be matched"}


def reason_sentence(entry: WantListEntry) -> str | None:
    from .. import reasons

    return reasons.sentence(entry.reason_code, entry.reason_details or {}) if entry.reason_code else None


__all__ = ["AUTHOR_SEPARATOR", "BUCKET_ORDER", "BUCKET_TITLES", "Summary", "counts", "create_from_csv",
           "create_from_records",
           "create_from_text", "entries", "get", "lists", "open_count", "reason_sentence", "summary"]
