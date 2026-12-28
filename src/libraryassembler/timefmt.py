"""A moment as markup: one ``<time>`` element that a page shows in the viewer's own time zone.

``static/layout.js`` rewrites the element's text in the browser's locale and zone; without script the text stays the
same moment in UTC, labelled as such. Shared by the template filter (``ui.local_time``) and by the media page's
"where each field came from" sentences, which carry a moment inside a sentence.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from markupsafe import Markup, escape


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


#: How a sentence from ``reasons.py`` writes a moment: "2026-12-21 09:30 UTC". The API and the agent server keep the
#: sentence as it is; a page shows each such moment in the viewer's own time zone.
_UTC_TEXT = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}) UTC")


def with_local_times(text: object) -> Markup:
    """``text`` with every "2026-12-21 09:30 UTC" in it drawn as a ``<time>`` element; the rest is escaped as usual."""
    shown = str(text)
    parts: list[Markup] = []
    end = 0
    for found in _UTC_TEXT.finditer(shown):
        parts.append(escape(shown[end:found.start()]))
        year, month, day, hour, minute = (int(group) for group in found.groups())
        parts.append(time_element(datetime(year, month, day, hour, minute, tzinfo=timezone.utc)))
        end = found.end()
    parts.append(escape(shown[end:]))
    return Markup("").join(parts)
