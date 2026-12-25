"""The setup checklist: what an admin still has to do to get the library working (spec section 5, #123).

After the first admin is made, admins land on a checklist: roots; metadata (Hardcover is optional); the download client
and indexers through Prowlarr; bringing in an existing library; then the optional things (the drop folder, a
notification target, more members). Each item says whether it is done and links to its settings page. An item that
belongs to a later slice is listed as **not available yet**, and the checklist does not pretend otherwise.

It is shown on the home page to admins until every **required** item is done. An **optional** item can be dismissed;
the dismissal is remembered, and the checklist page (under Settings) brings dismissed items back.

Required, from section 5: for organizing a kind, that kind's root; for getting media, a root, a client and an indexer.
So the required items are the roots and the download client with its indexers.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..members import service as members
from ..members.service import Acting
from ..settings import service as settings
from . import roots
from .kinds import MediaKind

DISMISSED = "checklist_dismissed"


@dataclass(frozen=True, slots=True)
class Item:
    key: str
    title: str
    about: str
    required: bool
    #: Where to do it, from the application root. ``None`` while the page does not exist yet.
    link: str | None
    done: bool
    #: ``None`` when it can be done now; else the sentence saying which slice builds it.
    unavailable: str | None = None
    dismissed: bool = False
    #: Lines of detail, such as which kinds have a root.
    details: tuple[str, ...] = ()

    @property
    def state(self) -> str:
        if self.unavailable:
            return "not available yet"
        return "done" if self.done else "not done"

    @property
    def can_dismiss(self) -> bool:
        return not self.required and not self.done and not self.dismissed


#: Items that belong to a later slice: key -> where they arrive. A test can take one out to see the checklist finish.
LATER = {
    "adoption": "Bringing in an existing library arrives with adoption (slice 11).",
    "notifications": "Notification targets arrive with notifications (slice 12).",
}


def items(session: Session) -> list[Item]:
    """The checklist as it stands, in the order of section 5."""
    from ..retrieval import connections  # retrieval imports the library, so it is looked up when needed

    status = roots.status(session)
    dismissed = set(settings.get(session, DISMISSED))
    drop = settings.get(session, "drop_folder")
    token = settings.get(session, "hardcover_token")
    people = len(members.members(session))
    kinds = tuple(f"{kind.label}: {'set up' if status[kind] else 'not set up'}" for kind in MediaKind)

    def item(key, title, about, required, link, done, details=()):
        return Item(key, title, about, required, link, done, LATER.get(key), key in dismissed, tuple(details))

    return [
        item("roots", "Library roots", "The folder each kind of media is organized into. A kind with no root cannot "
             "be organized, requested or uploaded.", True, "/settings/library", any(status.values()), kinds),
        item("metadata", "Metadata", "Open Library and Audnexus work with no account. A Hardcover token is optional "
             "and adds series, narrators and audiobook search.", False, "/settings/metadata", token is not None),
        item("downloading", "Download client and indexers", "Through Prowlarr. Needed to get media that is missing.",
             True, "/settings/downloading", connections.ready(session)),
        item("adoption", "Bring in an existing library", "Calibre or plain folders, through a preview you can read "
             "before anything moves.", False, None, False),
        item("drop_folder", "Drop folder", "An optional folder the library watches for files you put there.", False,
             "/settings/library", drop is not None),
        item("notifications", "A notification target", "So the library can tell you when something needs you.", False,
             None, False),
        item("members", "More members", "Everyone in the household gets their own sign-in.", False,
             "/settings/members", people > 1),
    ]


def required_done(entries: list[Item]) -> bool:
    """Whether every required item is done. An item that is not available yet is not done."""
    return all(entry.done and not entry.unavailable for entry in entries if entry.required)


def showing(session: Session) -> list[Item]:
    """What the home page shows an admin: the items not dismissed, or nothing once every required item is done."""
    entries = items(session)
    if required_done(entries):
        return []
    return [entry for entry in entries if not entry.dismissed]


def dismiss(session: Session, acting: Acting, key: str) -> None:
    """Dismiss an optional item that is not done. Anything else is refused by returning without a change."""
    entries = {entry.key: entry for entry in items(session)}
    entry = entries.get(key)
    if entry is None or not entry.can_dismiss:
        raise KeyError(key)
    settings.change(session, acting, {DISMISSED: sorted({*settings.get(session, DISMISSED), key})})


def reopen(session: Session, acting: Acting) -> bool:
    """Bring every dismissed item back. ``True`` if there were any."""
    return bool(settings.change(session, acting, {DISMISSED: []}))


__all__ = ["DISMISSED", "Item", "LATER", "dismiss", "items", "reopen", "required_done", "showing"]
