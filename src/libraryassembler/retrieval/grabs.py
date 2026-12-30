"""Getting a wanted media: searching, grabbing, following a download, importing it, and what failure does (spec 4.6,
#203).

**One round (``tick``)** is what the worker runs every 30 seconds: it asks the clients about every live grab, and then
starts searches for wanted media that are due, as many as there are free places (setting: at most 3 grabs at once).

**Searching.** A media that is wanted, holds no copy, has no grab in progress and does not need a person is searched
at once and then on a schedule with backoff while it is still missing (PROPOSED: 1 h, 4 h, 12 h, then daily). Every
indexer that may be asked is asked (``indexers.search_all``), the candidates are judged and ranked (``judge``), and
the best one whose protocol has a working client is handed to the highest-priority such client. Releases already tried
and refused or failed for this media are not picked again.

**A grab** is one attempt: ``grabbed``, ``downloading``, then, when the client says the files are complete,
``downloaded`` (their files are hardlinked on the same filesystem, or copied across filesystems, never moved, into
ingestion as an arrival of source usenet or torrent, which identifies and places them), then ``imported`` when the
media holds a copy, which is the only thing that clears the wanted flag. A Usenet job is then cleared from the client;
a torrent goes on ``seeding`` until its goal is met (the indexer's override, else the release's own, else the
household's: a ratio or a time, whichever comes first) and only then is removed with its data. The library never
modifies a seeding file.

**Failure.** A Usenet job the client reports failed, a torrent in error or with its files missing, a torrent that made
no progress for the stall timeout or whose metadata never came, and files that are not what was wanted: the job is
removed with its data, the release is blocklisted, the grab is ``failed`` and counted, and the media is searched again
at once. At the retry cap the media **needs attention** (one reason) and stays wanted; a person's "search again"
starts the count over. **Setup problems never blocklist and never count**: a client that cannot be reached, no mapping
for the folder it reports, a kind with no root. The grab is ``held`` (shown as waiting) and tried again every round. A
person's cancel removes the job and blocklists nothing.

Everything is in the database, so a restart loses nothing; each step is an activity on the spine credited to the
library's ``retrieval`` component (or to the member who asked)."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import reasons
from ..ingestion import identify, service as ingestion
from ..ingestion.models import Arrival, ItemState, Source
from ..ingestion.split import EVIDENCE_FORMATS, EXTRA_FORMATS
from ..library import fields, roots
from ..library import series as series_service
from ..library import media as media_service
from ..library.kinds import MediaKind
from ..library.models import Media
from ..library.names import main_title
from ..members.roles import Role
from ..members.service import Acting
from ..provenance import recording
from ..provenance.models import Entity
from ..provenance.recording import Actor, Cause, NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind, Through
from ..refusal import Refusal
from ..settings import service as settings
from . import clients, connections, indexers, judge
from .clients import Adapter, ClientError, ClientStatus
from .http import Transport
from .models import (DownloadClient, Grab, GrabState, Indexer, Intent, Protocol, Release, SearchStatus, State)

#: How long after a search that found nothing the next one is due (PROPOSED; spec 4.6 says "with backoff").
SEARCH_BACKOFF = (timedelta(hours=1), timedelta(hours=4), timedelta(hours=12), timedelta(hours=24))
#: A tick starts at most this many searches, so one round never spends minutes on indexers.
SEARCHES_PER_TICK = 2
log = logging.getLogger(__name__)
GRABBER = Acting(Actor.library("retrieval"), Role.MEMBER, Through.BACKGROUND, None)

#: ``client -> adapter``. Tests put a fake here; ``clients.adapter_for`` is the real one.
_FACTORY: Callable[[DownloadClient], Adapter] = lambda client: clients.adapter_for(client)  # noqa: E731


def set_adapter_factory(factory: Callable[[DownloadClient], Adapter] | None) -> None:
    global _FACTORY
    _FACTORY = factory or (lambda client: clients.adapter_for(client))


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- reads --------------------------------------------------------------------------------------------------------


def get(session: Session, grab_id: int) -> Grab:
    grab = session.get(Grab, grab_id)
    if grab is None:
        raise Refusal("grab_not_found", {"grab_id": grab_id})
    return grab


def grabs_of(session: Session, media_id: int) -> list[Grab]:
    return list(session.scalars(select(Grab).where(Grab.media_id == media_id).order_by(Grab.id.desc())))


def active_count(session: Session) -> int:
    """The grabs holding one of the concurrent places."""
    session.flush()  # sessions here do not autoflush, and what a round just changed must count
    states = [state.value for state in GrabState if state.active]
    return session.scalar(select(func.count(Grab.id)).where(Grab.state.in_(states))) or 0


def in_progress(session: Session, media_id: int) -> Grab | None:
    """The grab of this media that has not finished, if there is one."""
    session.flush()  # sessions here do not autoflush, and what a round just changed must count
    states = [state.value for state in GrabState if state.live and state is not GrabState.SEEDING]
    return session.scalars(select(Grab).where(Grab.media_id == media_id, Grab.state.in_(states))
                           .order_by(Grab.id.desc())).first()


def status_of(session: Session, media_id: int) -> SearchStatus:
    found = session.get(SearchStatus, media_id)
    if found is None:
        found = SearchStatus(media_id=media_id, backoff_step=0, updated_at=_now())
        session.add(found)
        session.flush()
    return found


def counted_failures(session: Session, media_id: int) -> int:
    """Failures that blocklisted their release since the last time a person asked to search again."""
    session.flush()  # sessions here do not autoflush, and what a round just changed must count
    since = (session.get(SearchStatus, media_id) or SearchStatus(media_id=media_id)).retry_since
    statement = select(func.count(Grab.id)).where(Grab.media_id == media_id, Grab.counted.is_(True))
    if since is not None:
        statement = statement.where(Grab.finished_at >= since)
    return session.scalar(statement) or 0


def _media_entity(session: Session, media_id: int) -> list[Entity]:
    found = session.scalar(select(Entity).where(Entity.kind == EntityKind.MEDIA.value,
                                                Entity.subject_id == str(media_id)).order_by(Entity.id.desc()))
    return [found] if found is not None else []


def _record(session: Session, acting: Acting, grab: Grab, what: str, *,
            outcome: ActivityOutcome = ActivityOutcome.SUCCEEDED, cause: Cause | None = None,
            now: datetime | None = None) -> None:
    """One activity for a step of a grab, visible in the media's History."""
    if cause is None and what == "grabbed" and grab.forced:
        cause = Cause("manual_forced_pick", reasons.Outcome.MANUAL, {"member": acting.actor.responsible.name})
    recording.record(
        session, ActivityKind.GRAB, acting.actor, through=acting.through, outcome=outcome, cause=cause,
        used=_media_entity(session, grab.media_id), now=now,
        generated=[NewEntity(EntityKind.GRAB, subject_id=str(grab.id),
                             attributes={"media_id": grab.media_id, "release": grab.release.title[:200],
                                         "state": grab.state, "step": what, "forced": grab.forced,
                                         "intent": grab.intent})])


# --- the client of a grab ---------------------------------------------------------------------------------------


def usable_client(session: Session, protocol: str) -> DownloadClient | None:
    """The highest-priority client for a protocol that is switched on and not known to be failing."""
    for client in connections.clients(session):
        if client.enabled and client.state != State.OFF.value and client.protocol.value == protocol:
            return client
    return None


def has_client(session: Session, protocol: str) -> bool:
    """Whether any client for this protocol is set up and switched on, working or not."""
    return any(client.enabled and client.protocol.value == protocol for client in connections.clients(session))


def _clear_missing_clients(session: Session, when: datetime) -> None:
    """A media that waited for a client to be set up is searched again as soon as one is."""
    for status in session.scalars(select(SearchStatus).where(
            SearchStatus.attention_code == "connection_client_unreachable")):
        protocol = ((status.attention_details or {}).get("connection", "").split() or ["", ""])[1]
        if has_client(session, protocol):
            status.attention_code, status.attention_details = None, None
            status.next_search_at, status.updated_at = None, when


def _adapter(client: DownloadClient) -> Adapter:
    return _FACTORY(client)


# --- starting a grab ----------------------------------------------------------------------------------------------


def grab(session: Session, acting: Acting, media: Media, release: Release, *, forced: bool = False,
         intent: str = Intent.FILL.value, target_copy_id: int | None = None, now: datetime | None = None,
         bundle_of: str | None = None) -> Grab:
    """Hand a release to the best client for its protocol and record the attempt.

    A client that cannot be reached, or none being set up for the protocol, leaves the grab ``held`` (waiting): a setup
    problem. A release the client will not take fails the grab without counting and without a blocklist (the release is
    still never picked again for this media).
    """
    when = now or _now()
    attempt = Grab(media_id=media.id, release_id=release.id, intent=intent, target_copy_id=target_copy_id,
                   state=GrabState.GRABBED.value, held=False, forced=forced, counted=False, bundle_of=bundle_of,
                   requested_by=acting.actor.responsible.name, last_progress=0.0, created_at=when, updated_at=when)
    session.add(attempt)
    session.flush()
    client = usable_client(session, release.protocol)
    if client is None:
        _hold(session, attempt, "connection_client_unreachable",
              {"connection": f"a {release.protocol} download client", "error": "none is set up and switched on"},
              when)
        _record(session, acting, attempt, "grabbed", now=when)
        return attempt
    attempt.client_id = client.id
    try:
        attempt.handle = _adapter(client).add(release.link, title=release.title, token=str(attempt.id))
    except ClientError as error:
        if error.setup:
            _hold(session, attempt, "connection_client_unreachable", {"connection": client.name, "error": str(error)},
                  when)
            _record(session, acting, attempt, "grabbed", now=when)
        else:
            _fail(session, attempt, "grab_client_refused", {"client": client.name, "client_message": str(error)},
                  block=False, count=False, now=when, acting=acting, remove=False)
        return attempt
    _record(session, acting, attempt, "grabbed", now=when)
    return attempt


def _hold(session: Session, attempt: Grab, code: str, details: dict, when: datetime) -> None:
    """Wait on a setup problem. It is shown, never counted, and tried again by the next round."""
    outcome = next(iter(reasons.get(code).outcomes))
    attempt.held = True
    attempt.reason_code = code
    attempt.reason_details = reasons.record(code, outcome, details)
    attempt.updated_at = when
    session.flush()


def _release_hold(attempt: Grab, when: datetime) -> None:
    if attempt.held:
        attempt.held, attempt.reason_code, attempt.reason_details, attempt.updated_at = False, None, None, when


# --- failure ----------------------------------------------------------------------------------------------------


def _fail(session: Session, attempt: Grab, code: str, details: dict, *, block: bool, count: bool, now: datetime,
          acting: Acting = GRABBER, remove: bool = True, with_data: bool = True) -> None:
    """End a grab as failed: remove the job and its data, blocklist the release if the failure calls for it, count it
    toward the retry cap if it blocklisted, and make the media due for a search again."""
    if remove and attempt.client is not None and attempt.handle:
        try:
            _adapter(attempt.client).remove(attempt.handle, with_data=with_data)
        except ClientError:
            pass  # the client is down: the job stays there, and the grab is over anyway
    outcome = reasons.Outcome.BLOCKLISTED if block else reasons.Outcome.GRAB_FAILED
    stored = reasons.record(code, outcome, details)
    attempt.state, attempt.held = GrabState.FAILED.value, False
    attempt.reason_code, attempt.reason_details = code, stored
    attempt.counted, attempt.finished_at, attempt.updated_at = count, now, now
    session.flush()
    if block:
        judge.block(session, acting, attempt.release, code=code, details=stored, now=now)
    _record(session, acting, attempt, "failed", outcome=ActivityOutcome.FAILED,
            cause=Cause(code, outcome, stored), now=now)
    status = status_of(session, attempt.media_id)
    status.next_search_at, status.updated_at = None, now
    _cap(session, attempt.media, status, now)


def mark_failed(session: Session, acting: Acting, grab_id: int, *, note: str | None = None,
                now: datetime | None = None) -> Grab:
    """A person says this download is bad (#263): the job leaves the client (with its data, unless it was already
    filed: the files are in the library and a torrent keeps seeding from its own), the release is blocklisted with the
    manual reason and the note, the failure counts toward the retry cap, and the media is searched again at once, which
    skips this release because it is blocked.

    Refused (``grab_not_markable``) for a grab that is already over: failed or cancelled."""
    when = now or _now()
    attempt = get(session, grab_id)
    if GrabState(attempt.state) in (GrabState.FAILED, GrabState.CANCELLED):
        raise Refusal("grab_not_markable", {"grab_id": attempt.id, "state": attempt.state})
    details: dict = {"member": acting.actor.responsible.name}
    if note and note.strip():
        details["note"] = note.strip()
    _fail(session, attempt, "manual_blocked_by_member", details, block=True, count=True, now=when, acting=acting,
          with_data=attempt.arrival_id is None)
    return attempt


def _cap(session: Session, media: Media, status: SearchStatus, now: datetime) -> None:
    cap = int(settings.get(session, "retry_cap"))
    if counted_failures(session, media.id) >= cap and status.attention_code is None:
        status.attention_code = "attention_retry_cap_reached"
        status.attention_details = reasons.record("attention_retry_cap_reached", reasons.Outcome.NEEDS_ATTENTION,
                                                  {"cap": cap})
        status.updated_at = now


def search_again(session: Session, acting: Acting, media_id: int, *, now: datetime | None = None) -> SearchStatus:
    """A person asks for the search to start over: the failures so far stop counting and the media is due at once."""
    when = now or _now()
    media = media_service.get(session, media_id)
    status = status_of(session, media.id)
    status.retry_since, status.attention_code, status.attention_details = when, None, None
    status.next_search_at, status.backoff_step, status.updated_at = None, 0, when
    session.flush()
    return status


# --- following a grab ---------------------------------------------------------------------------------------------


def _stall_timeout(session: Session) -> timedelta:
    return timedelta(hours=int(settings.get(session, "stall_timeout_hours")))


def _files(path: Path) -> Iterator[tuple[str, Path]]:
    """The files of a finished download, by the name each has inside it, as paths so same-filesystem downloads can be
    hardlinked into ingestion without duplicating their bytes (#294)."""
    if path.is_file():
        yield path.name, path
        return
    for found in sorted(path.rglob("*")):
        if found.is_file():
            yield found.relative_to(path).as_posix(), found


def _found_summary(files: list[tuple[str, Path]]) -> str:
    """Describe what a rejected download actually contained so Activity and History say why (#291)."""
    if not files:
        return "empty folder"
    exts = sorted({name.rsplit(".", 1)[-1].casefold() for name, _ in files if "." in name})
    if not exts:
        return "files with no extension"
    return f"no files the library takes (found: {', '.join(exts[:8])})"


#: Retrieved downloads carry covers, cue sheets and .nfo files, but not arbitrary .txt tracker ads (#296).
DOWNLOAD_EXTRA_FORMATS = EXTRA_FORMATS - {"txt"}


def _prefer_best_format(kind: MediaKind, files: list[tuple[str, Path]], formats: list[str], *,
                        bundle: bool = False) -> list[tuple[str, Path]]:
    """Keep the household's highest-ranked ebook format when a download bundles sibling formats (#296)."""
    if kind is not MediaKind.BOOK:
        return files
    format_set = set(formats)
    parts = [(name, path) for name, path in files
             if "." in name and name.rsplit(".", 1)[-1].casefold() in format_set]
    if len(parts) <= 1:
        return files
    by_stem: dict[str, list[tuple[str, Path]]] = {}
    for name, path in parts:
        stem = name.rsplit(".", 1)[0].casefold()
        by_stem.setdefault(stem, []).append((name, path))
    chosen = [min(group, key=lambda pair: formats.index(pair[0].rsplit(".", 1)[-1].casefold()))
              for group in by_stem.values()]
    if not bundle and len(chosen) > 1:
        exts = [name.rsplit(".", 1)[-1].casefold() for name, _ in chosen]
        if len(set(exts)) == len(exts):
            chosen = [min(chosen, key=lambda pair: formats.index(pair[0].rsplit(".", 1)[-1].casefold()))]
    keep = {name for name, _ in chosen} | {
        name for name, _ in files if "." in name and name.rsplit(".", 1)[-1].casefold() not in format_set
    }
    return [(name, path) for name, path in files if name in keep]


def _ingest(session: Session, attempt: Grab, status: ClientStatus, when: datetime) -> bool:
    """Take a finished download into ingestion. ``False`` when it is held or failed instead."""
    client = attempt.client
    mapped = clients.library_path(client, status.path)
    if mapped is None or not os.path.exists(mapped):
        shown = mapped or status.path or "(the client did not say)"
        _hold(session, attempt, "attention_path_mapping_missing", {"client": client.name, "path": shown}, when)
        _set_attention(session, attempt.media_id, attempt.reason_code, attempt.reason_details, when)
        return False
    kind = MediaKind(attempt.media.kind)
    formats = roots.formats_for(session, kind)
    allowed = set(formats) | DOWNLOAD_EXTRA_FORMATS | EVIDENCE_FORMATS
    all_files = list(_files(Path(mapped)))
    wanted = [(name, file_path) for name, file_path in all_files
              if "." in name and name.rsplit(".", 1)[-1].casefold() in allowed]
    wanted = _prefer_best_format(kind, wanted, formats, bundle=bool(attempt.bundle_of))
    try:
        source = Source.USENET if attempt.release.protocol == Protocol.USENET.value else Source.TORRENT
        arrival = ingestion.receive(session, GRABBER, kind.value, wanted, source=source, folder="downloads",
                                    limits=False)
    except Refusal as refusal:
        if refusal.code == "kind_not_set_up":
            _hold(session, attempt, "kind_not_set_up", {"kind": kind.label}, when)
            return False
        _fail(session, attempt, "grab_verification_mismatch",
              {"value": _found_summary(all_files), "expected": ", ".join(formats)},
              block=True, count=True, now=when)
        return False
    identify.identify_arrival(session, GRABBER, arrival, bundle_of=attempt.bundle_of,
                              expected_media=None if attempt.bundle_of else attempt.media)
    attempt.arrival_id, attempt.state, attempt.updated_at = arrival.id, GrabState.DOWNLOADED.value, when
    _release_hold(attempt, when)
    _set_attention(session, attempt.media_id, None, None, when)
    session.flush()
    _record(session, GRABBER, attempt, "downloaded", now=when)
    return True


def _set_attention(session: Session, media_id: int, code: str | None, details: dict | None, when: datetime) -> None:
    status = status_of(session, media_id)
    if code is None:
        if status.attention_code == "attention_path_mapping_missing":
            status.attention_code, status.attention_details, status.updated_at = None, None, when
    elif status.attention_code in (None, code):
        status.attention_code, status.attention_details, status.updated_at = code, details, when


def _seed_goal(session: Session, attempt: Grab) -> tuple[float, int]:
    """The ratio and the seconds a torrent seeds for: the indexer's override, else the release's own, else the
    household's. Seeding ends at whichever is reached first; a zero is no goal of that kind."""
    release, indexer = attempt.release, session.get(Indexer, attempt.release.indexer_id)
    ratio = next((value for value in (indexer.seed_ratio, release.minimum_ratio) if value is not None),
                 float(settings.get(session, "seed_ratio")))
    seconds = next((value for value in ((indexer.seed_days or 0) * 86400 if indexer.seed_days is not None else None,
                                        release.minimum_seed_seconds) if value is not None),
                   int(settings.get(session, "seed_days")) * 86400)
    return ratio, seconds


def seed_goal_met(session: Session, attempt: Grab, status: ClientStatus) -> bool:
    ratio, seconds = _seed_goal(session, attempt)
    if ratio <= 0 and seconds <= 0:
        return True
    return bool((ratio > 0 and (status.ratio or 0) >= ratio)
                or (seconds > 0 and (status.seeding_seconds or 0) >= seconds))


def _imported(session: Session, attempt: Grab, when: datetime) -> None:
    """The media holds a copy: the wanted flag clears, and the client is dealt with."""
    media = attempt.media
    if media.wanted:
        fields.edit(session, identify.library_acting(Through.BACKGROUND), media.id, {"wanted": False})
    arrival = session.get(Arrival, attempt.arrival_id) if attempt.bundle_of and attempt.arrival_id else None
    for item in arrival.items if arrival is not None else ():  # the other books the bundle held are not wanted now
        other = item.media
        if other is not None:
            session.refresh(other)
        if other is not None and other.id != media.id and other.copies and other.wanted:
            fields.edit(session, identify.library_acting(Through.BACKGROUND), other.id, {"wanted": False})
    status = status_of(session, media.id)
    status.attention_code, status.attention_details, status.next_search_at = None, None, None
    status.backoff_step, status.updated_at = 0, when
    torrent = attempt.release.protocol == Protocol.TORRENT.value
    attempt.state = GrabState.SEEDING.value if torrent else GrabState.IMPORTED.value
    attempt.updated_at = when
    _record(session, GRABBER, attempt, "imported", now=when)
    if not torrent:
        _finish(session, attempt, remove=True, when=when)


def _finish(session: Session, attempt: Grab, *, remove: bool, when: datetime) -> None:
    if remove and attempt.client is not None and attempt.handle:
        _adapter(attempt.client).remove(attempt.handle, with_data=True)
    attempt.state, attempt.finished_at, attempt.updated_at = GrabState.DONE.value, when, when
    session.flush()
    _record(session, GRABBER, attempt, "done", now=when)


def poll(session: Session, attempt: Grab, *, now: datetime | None = None) -> None:
    """Ask the client about one live grab and do what the answer calls for."""
    when = now or _now()
    state = GrabState(attempt.state)
    if attempt.client is None or not attempt.handle:  # held before any client took it: try to place it again
        if attempt.held and state is GrabState.GRABBED:
            _retry_placement(session, attempt, when)
        return
    if state is GrabState.DOWNLOADED:
        _settle(session, attempt, when)
        return
    try:
        status = _adapter(attempt.client).status(attempt.handle)
    except ClientError as error:  # whatever it is, asking how a job is doing says nothing about the release
        _hold(session, attempt, "connection_client_unreachable",
              {"connection": attempt.client.name, "error": str(error)}, when)
        return
    if attempt.reason_code == "connection_client_unreachable":
        _release_hold(attempt, when)
    if state is GrabState.SEEDING:
        _seed(session, attempt, status, when)
        return
    protocol = attempt.release.protocol
    name = attempt.client.name
    if status.state == clients.MISSING:
        code = "grab_usenet_failure" if protocol == Protocol.USENET.value else "grab_torrent_error"
        _fail(session, attempt, code, {"client": name, "client_message": "the client no longer has this download"},
              block=True, count=True, now=when, remove=False)
    elif status.state == clients.FAILED:
        code = "grab_usenet_failure" if protocol == Protocol.USENET.value else "grab_torrent_error"
        _fail(session, attempt, code, {"client": name, "client_message": status.message or ""}, block=True,
              count=True, now=when)
    elif status.state == clients.DOWNLOADED:
        if attempt.held and attempt.reason_code == "attention_path_mapping_missing":
            _release_hold(attempt, when)
        _ingest(session, attempt, status, when)
    else:
        _progress(session, attempt, status, when)


def _progress(session: Session, attempt: Grab, status: ClientStatus, when: datetime) -> None:
    attempt.state = GrabState.DOWNLOADING.value if status.state != clients.QUEUED else attempt.state
    if status.progress > attempt.last_progress or attempt.last_progress_at is None:
        attempt.last_progress, attempt.last_progress_at = status.progress, when
    attempt.updated_at = when
    if attempt.release.protocol != Protocol.TORRENT.value or status.state == clients.PAUSED:
        return
    timeout = _stall_timeout(session)
    seconds = int(timeout.total_seconds())
    if status.metadata_pending:
        attempt.metadata_since = attempt.metadata_since or when
        if when - attempt.metadata_since >= timeout:
            _fail(session, attempt, "grab_metadata_never_resolved", {"timeout": seconds}, block=True, count=True,
                  now=when)
        return
    attempt.metadata_since = None
    if attempt.last_progress_at is not None and when - attempt.last_progress_at >= timeout:
        _fail(session, attempt, "grab_stalled", {"timeout": seconds}, block=True, count=True, now=when)


def _seed(session: Session, attempt: Grab, status: ClientStatus, when: datetime) -> None:
    if status.state == clients.MISSING:
        _finish(session, attempt, remove=False, when=when)  # somebody removed it: nothing is left to look after
    elif seed_goal_met(session, attempt, status):
        _finish(session, attempt, remove=True, when=when)


_WAITING_ITEM_STATES = frozenset({
    ItemState.QUEUED.value, ItemState.IDENTIFIED.value, ItemState.ORGANIZING.value, ItemState.IN_REVIEW.value,
})


def _arrival_settled_empty(session: Session, attempt: Grab) -> bool:
    """True when every item of the grab's arrival has finished (none queued/organizing/in review)."""
    arrival = session.get(Arrival, attempt.arrival_id) if attempt.arrival_id else None
    if arrival is None or not arrival.items:
        return False
    return all(item.state not in _WAITING_ITEM_STATES for item in arrival.items)


def _settle(session: Session, attempt: Grab, when: datetime) -> None:
    """A downloaded grab becomes imported once the media holds a copy (ingestion identified and placed it).

    If every item in its arrival reached a terminal state (failed, unidentified, removed, or organized elsewhere)
    without producing a copy for this media, end the grab instead of leaving it stuck as 'being filed' (#287).
    """
    media = attempt.media
    session.refresh(media)
    if attempt.intent == Intent.REPLACE.value and attempt.target_copy_id:
        if not _replace_old_copy(session, attempt, when) and _arrival_settled_empty(session, attempt):
            _fail(session, attempt, "grab_verification_mismatch",
                  {"value": "the download did not produce a copy for this book", "expected": media.title},
                  block=False, count=False, now=when, remove=False)
        return
    if media.copies:
        _imported(session, attempt, when)
        return
    if _arrival_settled_empty(session, attempt):
        _fail(session, attempt, "grab_verification_mismatch",
              {"value": "the download did not produce a copy for this book", "expected": media.title},
              block=False, count=False, now=when, remove=False)


def _replace_old_copy(session: Session, attempt: Grab, when: datetime) -> bool:
    """A replacing grab is imported only once the new copy is organized; then the copy it replaces goes to the recycle
    area (journaled, restorable, #23). While the new copy is still being filed, or waits in review, nothing moves.

    Moving the old copy commits (its journal is written first), which cannot happen inside the savepoint a round gives
    each grab, so it is queued here and done by ``finish_replacements`` when the round has followed every grab."""
    arrival = session.get(Arrival, attempt.arrival_id) if attempt.arrival_id else None
    new = [item.copy_id for item in (arrival.items if arrival is not None else [])
           if item.state == "organized" and item.copy_id and item.copy_id != attempt.target_copy_id]
    if new:
        if attempt.id not in session.info.setdefault("replacing", []):
            session.info["replacing"].append(attempt.id)
        return True
    return False


def finish_replacements(session: Session, when: datetime) -> int:
    """Recycle the old copy of every replacing grab whose new copy is organized, and finish those grabs."""
    from ..ingestion import recycle

    done = 0
    for grab_id in list(session.info.pop("replacing", [])):
        attempt = session.get(Grab, grab_id)
        if attempt is None or attempt.intent != Intent.REPLACE.value or attempt.state != GrabState.DOWNLOADED.value:
            continue
        try:
            recycle.remove_copy(session, GRABBER, attempt.target_copy_id, as_library=True)
        except Refusal:
            pass  # the old copy was removed or restored already: the new one stands
        session.refresh(attempt.media)
        _imported(session, attempt, when)
        done += 1
    return done


def _retry_placement(session: Session, attempt: Grab, when: datetime) -> None:
    """A grab that no client took (none set up, or it was down) is placed again when a client is there."""
    client = usable_client(session, attempt.release.protocol)
    if client is None:
        return
    attempt.client_id = client.id
    session.flush()
    session.refresh(attempt)
    try:
        attempt.handle = _adapter(client).add(attempt.release.link, title=attempt.release.title,
                                              token=str(attempt.id))
    except ClientError as error:
        attempt.client_id = None
        if error.setup:
            _hold(session, attempt, "connection_client_unreachable", {"connection": client.name, "error": str(error)},
                  when)
        else:
            _fail(session, attempt, "grab_client_refused", {"client": client.name, "client_message": str(error)},
                  block=False, count=False, now=when, remove=False)
        return
    _release_hold(attempt, when)
    _record(session, GRABBER, attempt, "grabbed", now=when)


def cancel(session: Session, acting: Acting, grab_id: int, *, now: datetime | None = None) -> Grab:
    """A person stops a grab: the job leaves the client with its data, nothing is blocklisted, nothing counts."""
    when = now or _now()
    attempt = get(session, grab_id)
    if not GrabState(attempt.state).live:
        raise Refusal("grab_not_cancellable", {"grab_id": attempt.id, "state": attempt.state})
    if attempt.client is not None and attempt.handle:
        try:
            _adapter(attempt.client).remove(attempt.handle, with_data=GrabState(attempt.state) is not GrabState.SEEDING
                                            and attempt.arrival_id is None)
        except ClientError:
            pass
    attempt.state, attempt.held, attempt.finished_at, attempt.updated_at = GrabState.CANCELLED.value, False, when, when
    attempt.reason_code, attempt.reason_details = None, None
    session.flush()
    _record(session, acting, attempt, "cancelled", now=when)
    status = status_of(session, attempt.media_id)
    status.next_search_at, status.updated_at = when + SEARCH_BACKOFF[0], when
    return attempt


# --- searching ----------------------------------------------------------------------------------------------------


def _tried(session: Session, media_id: int) -> set[int]:
    """The releases already given a chance for this media: a grab of them ended in failure, refusal or a cancel; and
    any release some grab is fetching now (a bundle is not fetched twice for the books it holds, #226)."""
    session.flush()
    live = [state.value for state in GrabState if state.live]
    return set(session.scalars(select(Grab.release_id).where(
        ((Grab.media_id == media_id) & Grab.state.in_([GrabState.FAILED.value, GrabState.CANCELLED.value]))
        | Grab.state.in_(live))))


def due(session: Session, now: datetime) -> list[Media]:
    """Wanted media with no copy and no grab in progress that need no person and whose search is due, oldest first."""
    session.flush()  # sessions here do not autoflush, and what a round just changed must count
    live = [state.value for state in GrabState if state.live and state is not GrabState.SEEDING]
    busy = select(Grab.media_id).where(Grab.state.in_(live))
    candidates = session.scalars(
        select(Media).outerjoin(SearchStatus, SearchStatus.media_id == Media.id)
        .where(Media.wanted.is_(True), Media.merged_into_id.is_(None), Media.id.not_in(busy),
               SearchStatus.attention_code.is_(None),
               (SearchStatus.next_search_at.is_(None)) | (SearchStatus.next_search_at <= now))
        .order_by(SearchStatus.last_searched_at.is_(None).desc(), SearchStatus.last_searched_at, Media.id))
    wanted = [media for media in candidates if not media.copies]
    return wanted + upgradable(session, now, busy)


def best_copy(session: Session, media: Media):
    """The held copy in the best-ranked format: the one an upgrade has to beat, and the one it replaces."""
    formats = roots.formats_for(session, MediaKind(media.kind))
    held = [copy for copy in media.copies if copy.state == "organized"]
    return min(held, key=lambda copy: (judge.format_rank(copy.format, formats), copy.id), default=None)


def upgradable(session: Session, now: datetime, busy) -> list[Media]:
    """Media held below the format their kind's "upgrade until" names, searched on the usual schedule (#264). Off for a
    kind unless an admin set it. Only format counts: one at or above the setting is done and is not searched again."""
    found: list[Media] = []
    for kind in MediaKind:
        until = settings.get(session, roots.upgrade_key(kind))
        formats = roots.formats_for(session, kind)
        if not until or until not in formats:
            continue
        due_now = session.scalars(
            select(Media).outerjoin(SearchStatus, SearchStatus.media_id == Media.id)
            .where(Media.kind == kind.value, Media.merged_into_id.is_(None), Media.id.not_in(busy),
                   SearchStatus.attention_code.is_(None),
                   (SearchStatus.next_search_at.is_(None)) | (SearchStatus.next_search_at <= now))
            .order_by(SearchStatus.last_searched_at.is_(None).desc(), SearchStatus.last_searched_at, Media.id))
        for media in due_now:
            best = best_copy(session, media)
            if best is not None and judge.format_rank(best.format, formats) > judge.format_rank(until, formats):
                found.append(media)
    return found


def search(session: Session, media: Media, *, now: datetime | None = None, transport: Transport | None = None
           ) -> Grab | None:
    """Search for one media now and grab the best release a working client can take. ``None`` if nothing was grabbed
    (the next search is then scheduled with backoff)."""
    when = now or _now()
    kind = MediaKind(media.kind)
    status = status_of(session, media.id)
    answers = indexers.search_all(session, kind, main_title(media.title), (media.author_names or [None])[0],
                                  now=when, **({"transport": transport} if transport else {}))
    replacing = best_copy(session, media)  # a media that holds a copy is only searched to upgrade it
    memberships = [judge.SeriesPlace(entry.series.name, entry.position) for entry in media.series_memberships]
    judged = judge.evaluate(session, [(item, found.candidates) for item, found in answers], kind=kind,
                            title=media.title, authors=media.author_names, formats=roots.formats_for(session, kind),
                            series=series_service.whole_series_wanted(session, media),
                            upgrade_over=replacing.format if replacing is not None else None,
                            memberships=memberships, other_titles=judge.sibling_titles(session, media))
    skip = _tried(session, media.id)
    status.last_searched_at, status.updated_at = when, when
    fresh = []
    bundles: dict[int, str] = {}
    for item in judged:
        if item.accepted:
            release = judge.remember(session, item.indexer, item.candidate, now=when)
            if release.id not in skip:
                fresh.append(release)
                if item.bundle_of:
                    bundles[release.id] = item.bundle_of
    # A release a working client can take comes before one that waits, held, for a client that is off or down. A
    # release whose protocol has no client at all is not grabbed: the media says what is missing instead.
    ordered = [r for r in fresh if usable_client(session, r.protocol)]
    ordered = ordered or [r for r in fresh if has_client(session, r.protocol)]
    if fresh and not ordered:
        protocol = fresh[0].protocol
        status.attention_code = "connection_client_unreachable"  # waiting on a setup problem, not a failure
        status.attention_details = reasons.record(
            "connection_client_unreachable", reasons.Outcome.CONNECTION,
            {"connection": f"a {protocol} download client", "error": "none is set up and switched on"})
        status.updated_at = when
        return None
    for release in ordered:
        attempt = grab(session, GRABBER, media, release, now=when, bundle_of=bundles.get(release.id),
                       **({"intent": Intent.REPLACE.value, "target_copy_id": replacing.id} if replacing else {}))
        status.next_search_at, status.backoff_step = None, 0
        if GrabState(attempt.state) is GrabState.FAILED:
            continue  # the client would not take this one: the next best
        return attempt
    step = min(status.backoff_step, len(SEARCH_BACKOFF) - 1)
    status.next_search_at, status.backoff_step = when + SEARCH_BACKOFF[step], status.backoff_step + 1
    return None


# --- the round ----------------------------------------------------------------------------------------------------


def tick(session: Session, now: datetime | None = None, *, transport: Transport | None = None) -> dict[str, int]:
    """One round: follow every live grab, then search for what is due while there are free places."""
    when = now or _now()
    done = {"polled": 0, "searched": 0, "grabbed": 0}
    live = [state.value for state in GrabState if state.live]
    for attempt in list(session.scalars(select(Grab).where(Grab.state.in_(live)).order_by(Grab.id))):
        try:
            with session.begin_nested():  # one grab that goes wrong leaves the others alone
                poll(session, attempt, now=when)
        except Exception:  # noqa: BLE001
            log.exception("Following grab %s failed", attempt.id)
            continue
        done["polled"] += 1
    finish_replacements(session, when)
    _clear_missing_clients(session, when)
    room = int(settings.get(session, "max_concurrent_grabs")) - active_count(session)
    if room <= 0 or not connections.ready(session):
        return done
    for media in due(session, when)[:SEARCHES_PER_TICK]:
        if room <= 0:
            break
        done["searched"] += 1
        if search(session, media, now=when, transport=transport) is not None:
            done["grabbed"] += 1
            room -= 1
    return done


__all__ = ["GRABBER", "SEARCHES_PER_TICK", "SEARCH_BACKOFF", "active_count", "best_copy", "cancel",
           "counted_failures", "due", "finish_replacements", "get", "grab", "grabs_of", "in_progress", "poll", "search",
           "search_again", "seed_goal_met", "set_adapter_factory", "status_of", "tick", "upgradable", "usable_client"]
