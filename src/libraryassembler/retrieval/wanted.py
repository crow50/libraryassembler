"""What the household sees and does about getting media: states, requests, interactive search, picking (spec 4.7).

The service layer for the Wanted page, the media page's "getting it" panel, interactive search and the Find page's
"Get it". Pages and the API call these; nothing here is a route.

* ``state_of`` says in one place where a media stands: held, downloading (with progress), waiting (a setup problem, with
  its reason), needs attention (one reason), or searching (and when the next search is).
* ``request_media`` is "Get it": it finds the media an ISBN or ASIN already names, or makes one, and marks it wanted.
* ``interactive`` searches every indexer that is offered to a person's search and lists **every** candidate with the
  library's verdict and, for a rejected one, the reason. ``pick`` grabs one: an accepted release as it is, a rejected
  one only with ``force`` (a person's choice overrides the rules and is recorded as such; it still gets
  post-download verification). Nothing here needs an admin: any member may request, search, pick, cancel, block and
  unblock.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import fields, media as media_service, merge, roots
from ..library import series as series_service
from ..library.kinds import MediaKind
from ..library.models import Media
from ..library.names import main_title
from ..members.service import Acting
from ..refusal import Refusal
from . import connections, grabs, indexers, judge
from .http import Transport
from .indexers import Candidate
from .models import Grab, GrabState, Indexer, Intent, Release, SearchStatus


@dataclass(frozen=True, slots=True)
class WantedState:
    """Where a media stands in being fetched, in words for a page."""

    code: str  # held, downloading, waiting, ingesting, attention, searching, idle
    label: str
    detail: str | None = None
    grab: Grab | None = None
    progress: float | None = None
    #: When the next search is due, for a page that shows it in the viewer's own time zone; ``detail`` has it in UTC.
    next_at: datetime | None = None

    @property
    def cancellable(self) -> bool:
        return self.grab is not None and GrabState(self.grab.state).live and self.grab.state != "seeding"


def state_of(session: Session, media: Media) -> WantedState:
    """The state of one media. A media with a copy is held, whatever else is still going on."""
    grab = grabs.in_progress(session, media.id)
    status = session.get(SearchStatus, media.id)
    if grab is not None:
        if grab.held and grab.reason_code:
            said = reasons.sentence(grab.reason_code, grab.reason_details or {})
            return WantedState("waiting", "waiting", said, grab)
        if grab.state == GrabState.DOWNLOADED.value:
            return WantedState("ingesting", "downloaded, being filed", None, grab)
        if grab.state == GrabState.DOWNLOADING.value:
            percent = round(grab.last_progress * 100)
            return WantedState("downloading", f"downloading {percent}%", None, grab, grab.last_progress)
        return WantedState("downloading", "grabbed", None, grab, 0.0)
    if media.copies:
        return WantedState("held", "held")
    if not media.wanted:
        return WantedState("idle", "not wanted")
    if status is not None and status.attention_code and status.attention_code.startswith("connection_"):
        return WantedState("waiting", "waiting",
                           reasons.sentence(status.attention_code, status.attention_details or {}))
    if status is not None and status.attention_code:
        return WantedState("attention", "needs attention",
                           reasons.sentence(status.attention_code, status.attention_details or {}))
    if not connections.ready(session):
        return WantedState("waiting", "waiting",
                           "Nothing can be searched yet: an admin has to set up an indexer and a download client "
                           "(Settings, Downloading).")
    if status is None or status.last_searched_at is None:
        return WantedState("searching", "searching", "It will be searched in a moment.")
    if status.next_search_at is None:
        return WantedState("searching", "searching")
    when = status.next_search_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return WantedState("searching", "searching", f"Nothing acceptable yet. The next search is at {when}.",
                       next_at=status.next_search_at)


def states_of(session: Session, media: Sequence[Media]) -> dict[int, WantedState]:
    return {item.id: state_of(session, item) for item in media}


def states_for(session: Session, media_ids: Sequence[int]) -> dict[int, WantedState]:
    """The states of media by id, for a page that has only their ids."""
    found = session.scalars(select(Media).where(Media.id.in_(list(media_ids))))
    return states_of(session, list(found))


# --- requesting ---------------------------------------------------------------------------------------------------


def request_media(session: Session, acting: Acting, *, kind: str, title: str,
                  authors: str | Sequence[str] | None = None, isbn: str | None = None,
                  asin: str | None = None) -> tuple[Media, str]:
    """"Get it": the media these name, made if it is new, marked wanted. Returns it and what happened, in words
    (made, wanted, already wanted, held). A media that is held is never re-wanted by this: it says so."""
    pairs = media_service.identifier_pairs(isbn=isbn, asin=asin)
    found = None
    for scheme, value in pairs:
        found = found or media_service.find_by_identifier(session, scheme, value)
    if found is None:
        made = media_service.create_media(session, acting, kind=kind, title=title, authors=authors,
                                          identifier_pairs=pairs, wanted=True)
        return made, "made"
    merge.refuse_if_merged(session, found)
    if found.copies:
        return found, "held"
    if found.wanted:
        return found, "already wanted"
    fields.edit(session, acting, found.id, {"wanted": True})
    return found, "wanted"


# --- interactive search -------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """One candidate of an interactive search with the verdict on it."""

    judged: judge.Judged
    release: Release
    #: A held copy of the media is in a lower-ranked format than this release states (only format counts).
    upgrade: bool = False

    @property
    def verdict(self) -> str:
        if self.judged.accepted and self.judged.bundle_of:
            return f"accepted: this is the whole series “{self.judged.bundle_of}” you want"
        if self.judged.accepted and self.upgrade:
            return "accepted: an upgrade over the copy that is held"
        return "accepted" if self.judged.accepted else self.judged.rejection.sentence


@dataclass(frozen=True, slots=True)
class Interactive:
    media: Media
    rows: list[Row]
    #: Indexers that were not asked or did not answer, each with why, in words.
    notes: list[tuple[Indexer, str]]


def _note(skipped: str | None, error: str | None) -> str | None:
    if skipped is None:
        return None
    if skipped == "failed":
        return f"did not answer: {error or 'it failed'}"
    return {"off": "is switched off", "paused": "is paused after a failure and will be asked again later",
            "not used for this kind of search": "is not offered to a person's search"}.get(skipped, skipped)


def held_format(session: Session, media: Media, copy_id: int | None = None) -> str | None:
    """The format of the copy a release would be compared with: the one named, else the best-ranked one held."""
    formats = roots.formats_for(session, MediaKind(media.kind))
    held = [copy for copy in media.copies if copy_id is None or copy.id == copy_id]
    if not held:
        return None
    return min((copy.format for copy in held), key=lambda fmt: judge.format_rank(fmt, formats))


def _replace_target(session: Session, acting: Acting, media: Media, copy_id: int | None):
    """The copy a replacement is for. Refuses a copy that is not this media's or that this member may not remove, before
    anything is searched or grabbed."""
    from ..ingestion import recycle
    from ..library.models import Copy

    if copy_id is None:
        return None
    copy = session.get(Copy, copy_id)
    if copy is None or copy.media_id != media.id:
        raise Refusal("copy_not_found", {"copy_id": copy_id})
    if not recycle.may_remove(session, acting, copy):
        raise Refusal("recycle_admin_only", {"action": "Replacing this copy"})
    return copy


def _memberships(media: Media) -> list[judge.SeriesPlace]:
    return [judge.SeriesPlace(entry.series.name, entry.position) for entry in media.series_memberships]


def interactive(session: Session, acting: Acting, media_id: int, *, now: datetime | None = None,
                transport: Transport | None = None, replace_copy_id: int | None = None) -> Interactive:
    """Search every indexer a person's search is offered to and judge what comes back. Every candidate is kept (as a
    release) so a pick can name it; the rejected ones are listed after the accepted, each with its reason."""
    media = merge.get_open(session, media_id)
    kind = MediaKind(media.kind)
    formats = roots.formats_for(session, kind)
    target = _replace_target(session, acting, media, replace_copy_id)
    held = held_format(session, media, target.id if target else None)
    answers = indexers.search_all(session, kind, main_title(media.title), (media.author_names or [None])[0],
                                  now=now, interactive=True, **({"transport": transport} if transport else {}))
    judged = judge.evaluate(session, [(item, found.candidates) for item, found in answers], kind=kind,
                            title=media.title, authors=media.author_names, formats=formats,
                            series=series_service.whole_series_wanted(session, media),
                            upgrade_over=held if target else None, memberships=_memberships(media),
                            other_titles=judge.sibling_titles(session, media))
    rows = [Row(item, judge.remember(session, item.indexer, item.candidate, now=now),
                held is not None and judge.is_upgrade(item.format, held, formats)) for item in judged]
    notes = [(item, said) for item, found in answers if (said := _note(found.skipped, found.error))]
    return Interactive(media, rows, notes)


def _candidate(release: Release) -> Candidate:
    return Candidate(title=release.title, guid=release.guid, link=release.link, size=release.size,
                     categories=tuple(release.categories), published=release.published, protocol=release.protocol,
                     seeders=release.seeders, peers=release.peers, infohash=release.infohash,
                     password=release.password)


def pick(session: Session, acting: Acting, media_id: int, release_id: int, *, force: bool = False,
         now: datetime | None = None, replace_copy_id: int | None = None) -> Grab:
    """Grab a release a person chose. An accepted one is grabbed as it is; a rejected one is refused with its reason
    unless ``force``, which overrides the rules. A media that already has a grab in progress is refused."""
    media = merge.get_open(session, media_id)
    release = session.get(Release, release_id)
    if release is None:
        raise Refusal("release_not_found", {"release_id": release_id})
    if grabs.in_progress(session, media.id) is not None:
        raise Refusal("grab_already_in_progress", {"title": media.title})
    kind = MediaKind(media.kind)
    block = judge.blocked(session, release.indexer_id, _candidate(release))
    candidate = _candidate(release)
    memberships = _memberships(media)
    others = judge.sibling_titles(session, media)
    series = series_service.whole_series_wanted(session, media)
    bundle = None
    if series and judge.match_name(candidate.title, media.title, media.author_names,
                                   memberships=memberships, other_titles=others).verdict != "confident":
        bundle = judge.match_series_bundle(candidate.title, series, media.author_names)
    target = _replace_target(session, acting, media, replace_copy_id)
    held = held_format(session, media, target.id) if target else None
    rejection = judge.judge(candidate, kind=kind, title=media.title, authors=media.author_names,
                            formats=roots.formats_for(session, kind), block=block, bundle_of=bundle,
                            upgrade_over=held, memberships=memberships, other_titles=others)
    if rejection is not None and not force:
        raise Refusal(rejection.code, rejection.details)
    intent = Intent.REPLACE.value if target else Intent.ADD.value if media.copies else Intent.FILL.value
    return grabs.grab(session, acting, media, release, forced=rejection is not None, intent=intent, now=now,
                      target_copy_id=target.id if target else None,
                      bundle_of=bundle if rejection is None else None)


def block_release(session: Session, acting: Acting, release_id: int, note: str | None = None):
    release = session.get(Release, release_id)
    if release is None:
        raise Refusal("release_not_found", {"release_id": release_id})
    return judge.block(session, acting, release, code="manual_blocked_by_member", note=note)


def held_sentence(grab: Grab) -> str:
    """Why a grab waits, in words."""
    return reasons.sentence(grab.reason_code, grab.reason_details or {}) if grab.reason_code else ""


def for_media(session: Session, media_id: int) -> list[Grab]:
    """The grabs of a media, newest first, for its page."""
    return list(session.scalars(select(Grab).where(Grab.media_id == media_id).order_by(Grab.id.desc())))


def in_flight(session: Session) -> list[Grab]:
    """Grabs that have not finished (a torrent only seeding is not in flight), for the Activity page."""
    live = [state.value for state in GrabState if state.live and state is not GrabState.SEEDING]
    return list(session.scalars(select(Grab).where(Grab.state.in_(live)).order_by(Grab.id)))


__all__ = ["Interactive", "Row", "WantedState", "block_release", "for_media", "held_sentence", "in_flight",
           "interactive", "pick", "request_media", "state_of", "states_for", "states_of"]
