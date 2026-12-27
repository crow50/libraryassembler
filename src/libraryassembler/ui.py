"""What every server-rendered page shares: the menu, the role check behind it, and flash messages (ADR 0005).

A state change is a form post followed by a redirect, so the message about it has to survive the redirect and be
seen on the page it lands on. ``redirect_with_flash`` does both, and the layout (``templates/base.html``) shows the
message at the top of the page, above everything else. The pages work with no script at all; htmx only enhances.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from markupsafe import Markup
from flask import Flask, flash, g, make_response, redirect, render_template, request
from werkzeug.wrappers import Response

from .members.roles import Area, may
from .refusal import Refusal

#: The two kinds of message a state change can leave: it worked, or it was refused (spec section 5). A refusal
#: says why in the sentence of a reason from the closed list (``reasons.py``), never in free text.
CONFIRMATION = "confirmation"
REFUSAL = "refusal"
FLASH_CATEGORIES = (CONFIRMATION, REFUSAL)

#: The id of the flash area in the layout. A redirect that carries it as an anchor scrolls the message into view,
#: which the #60 prototype lacked: a refusal landed below the fold and nobody saw it.
FLASH_ANCHOR = "flash"


@dataclass(frozen=True, slots=True)
class MenuItem:
    label: str
    #: Where the page lives, from the application root (the base URL's sub-path is added when the link is drawn).
    path: str
    #: Shown only to an admin. Admin-only entries are hidden, not greyed out (spec section 5).
    admin_only: bool = False
    #: Whether the page exists. A link to a page that is not built is left out of the menu, not shown and dead; the
    #: slice that builds the page sets this and ``tests/test_layout.py`` fails if a page exists and the flag does not.
    built: bool = True


#: Spec section 5: "Menu: Library, Wanted, Add, Activity, Review, Follows, plus Settings for admins." Home is the
#: library. Review is in the list, so its path is settled, but it is hidden until its screen is built.
MENU = (
    MenuItem("Library", "/"),
    MenuItem("Wanted", "/wanted"),
    MenuItem("Add", "/add"),
    MenuItem("Activity", "/activity"),
    MenuItem("Review", "/review", built=False),
    MenuItem("Follows", "/follows"),
    MenuItem("Settings", "/settings", admin_only=True),
)


def current_member():
    """The signed-in member for this request, or ``None``. Sign-in (slice 1) puts them on ``g.member``."""
    return g.get("member")


def is_admin() -> bool:
    """The one role check behind every admin-only entry: the signed-in member may act in household settings.

    Nobody signed in is nobody's admin, so the admin-only entries stay hidden. The pages, the API and the menu all
    ask ``members.roles.may``; this only finds the role of the member at the page.
    """
    member = current_member()
    return member is not None and may(member.role, Area.HOUSEHOLD_SETTINGS)


def visible_menu() -> list[MenuItem]:
    admin = is_admin()
    return [item for item in MENU if item.built and (admin or not item.admin_only)]


def _is_current(item: MenuItem) -> bool:
    path = request.path.removeprefix(request.script_root) or "/"
    return path == item.path if item.path == "/" else path == item.path or path.startswith(item.path + "/")


def redirect_with_flash(location: str, message: str, category: str = CONFIRMATION) -> Response:
    """Leave ``message`` for the next page and redirect to ``location``, anchored on the flash area.

    Messages travel in the signed session cookie, which browsers cap at about 4 KB, so keep them to a sentence.
    """
    if category not in FLASH_CATEGORIES:
        raise ValueError(f"a flash message is a confirmation or a refusal, not {category!r}")
    flash(message, category)
    parts = urlsplit(location)
    if not parts.fragment:
        location = urlunsplit(parts._replace(fragment=FLASH_ANCHOR))
    return redirect(location, code=303)


def page_refusal(refusal: Refusal) -> Response:
    """Say a refusal as a page, with its sentence and the status its reason has. For a route that did not catch it."""
    return make_response(render_template("refusal.html", refusal=refusal), refusal.status)


def file_size(size: int) -> str:
    """A size as a person reads it: 912 bytes, 48.0 KB, 1.5 MB, 2.1 GB (decimal, like the reasons' sentences)."""
    if size < 1000:
        return f"{size} bytes"
    number = float(size)
    for unit in ("KB", "MB", "GB"):
        number /= 1000
        if number < 1000 or unit == "GB":
            return f"{number:.1f} {unit}"
    raise AssertionError("unreachable")  # pragma: no cover


def local_time(when: datetime | None, style: str = "datetime") -> Markup:
    """A moment as a ``<time>`` element: the page shows it in the viewer's own time zone, and says UTC without script.

    ``style`` is ``datetime`` (27 Dec 2026, 2:00 PM) or ``date`` (27 Dec 2026). The element carries the exact moment,
    so ``static/layout.js`` can rewrite its text; with no script the text is the same moment in UTC, labelled as such.
    A naive moment is taken to be UTC, which is how the database keeps them.
    """
    if when is None:
        return Markup("")
    moment = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)
    if style == "date":
        text = f"{moment.day} {moment:%b %Y}"
    else:
        text = f"{moment.day} {moment:%b %Y}, {moment:%H:%M} UTC"
    return Markup('<time datetime="{}" data-style="{}">{}</time>').format(
        moment.strftime("%Y-%m-%dT%H:%M:%SZ"), style, text)


def init_app(app: Flask) -> None:
    """Give every template the menu and what it needs to draw it."""
    app.add_template_filter(file_size, "file_size")
    app.add_template_filter(local_time, "local_time")

    @app.context_processor
    def layout_context() -> dict:
        return {
            "menu": visible_menu(),
            "is_current": _is_current,
            "flash_anchor": FLASH_ANCHOR,
            "app_name": app.config.get("APP_NAME", "LibraryAssembler"),
            "member": current_member(),
            "is_admin": is_admin,
        }


__all__ = [
    "CONFIRMATION",
    "FLASH_ANCHOR",
    "FLASH_CATEGORIES",
    "MENU",
    "MenuItem",
    "REFUSAL",
    "current_member",
    "file_size",
    "init_app",
    "is_admin",
    "page_refusal",
    "redirect_with_flash",
    "visible_menu",
]
