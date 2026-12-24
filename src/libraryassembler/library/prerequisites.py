"""A feature that is missing what it needs is switched off, with a banner that says what and links to the fix
(spec section 5, #123).

The first prerequisite is a root: a kind with none "shows as not set up and refuses a request or upload with the
reason". A page that needs a root says so with ``needs_root``; a service that would act on a kind asks
``require_root``. Both say the same sentence from the same place, so a banner and a refusal cannot disagree.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from flask import Flask, current_app, g, request
from sqlalchemy.orm import Session

from ..refusal import Refusal
from . import roots
from .kinds import MediaKind


@dataclass(frozen=True, slots=True)
class Banner:
    text: str
    #: The fix, as a path and its words; ``None`` for somebody who cannot do it (a plain member).
    link: str | None = None
    link_text: str | None = None


def require_root(session: Session, kind: MediaKind) -> None:
    """Refuse, with ``kind_not_set_up``, work on a kind that has no root yet."""
    if roots.root_for(session, kind) is None:
        raise Refusal("kind_not_set_up", {"kind": kind.label})


def banners_for(session: Session, kinds: tuple[MediaKind, ...], *, admin: bool) -> list[Banner]:
    """One banner for each of these kinds that has no root. An admin gets the link to the fix."""
    found = []
    for kind in kinds:
        if roots.root_for(session, kind) is not None:
            continue
        if admin:
            found.append(Banner(f"{kind.label} are not set up: they have no root folder yet.",
                                f"/settings/library#setting-{roots.root_key(kind)}", f"Set the {kind.noun} root"))
        else:
            found.append(Banner(f"{kind.label} are not set up: they have no root folder yet. "
                                "Ask an admin to set one."))
    return found


def needs_root(*kinds: MediaKind) -> Callable:
    """Mark a page as needing these kinds' roots. Its page shows a banner for each that is missing, and anything that
    changes something (a post) is refused with the reason until the root is set."""

    def mark(view: Callable) -> Callable:
        view.needs_roots = tuple(kinds)  # type: ignore[attr-defined]
        return view

    return mark


def init_app(app: Flask) -> None:
    from ..database import get_session
    from ..members.roles import Area, may

    @app.before_request
    def refuse_changes_without_a_root():
        view = app.view_functions.get(request.endpoint) if request.endpoint else None
        kinds = getattr(view, "needs_roots", ())
        if kinds and request.method not in ("GET", "HEAD", "OPTIONS") and g.get("member") is not None:
            for kind in kinds:
                require_root(get_session(), kind)

    @app.context_processor
    def banners() -> dict:
        view = current_app.view_functions.get(request.endpoint) if request.endpoint else None
        kinds = getattr(view, "needs_roots", ())
        member = g.get("member")
        if not kinds or member is None:
            return {"banners": []}
        return {"banners": banners_for(get_session(), kinds, admin=may(member.role, Area.HOUSEHOLD_SETTINGS))}


__all__ = ["Banner", "banners_for", "init_app", "needs_root", "require_root"]
