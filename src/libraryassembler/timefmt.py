"""A moment as markup: one ``<time>`` element that a page shows in the viewer's own time zone.

``static/layout.js`` rewrites the element's text in the browser's locale and zone; without script the text stays the
same moment in UTC, labelled as such. Shared by the template filter (``ui.local_time``) and by the media page's
"where each field came from" sentences, which carry a moment inside a sentence.
"""
from __future__ import annotations

from datetime import datetime, timezone

from markupsafe import Markup


def time_element(when: datetime | None, style: str = "datetime") -> Markup:
    """``style`` is ``datetime`` (27 Dec 2026, 2:00 PM) or ``date`` (27 Dec 2026). A naive moment is taken to be UTC,
    which is how the database keeps them."""
    if when is None:
        return Markup("")
    moment = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)
    if style == "date":
        text = f"{moment.day} {moment:%b %Y}"
    else:
        text = f"{moment.day} {moment:%b %Y}, {moment:%H:%M} UTC"
    return Markup('<time datetime="{}" data-style="{}">{}</time>').format(
        moment.strftime("%Y-%m-%dT%H:%M:%SZ"), style, text)
