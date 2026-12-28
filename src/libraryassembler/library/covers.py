"""Cover pictures for media, fetched once from Open Library and kept in the data directory.

The browser never talks to Open Library: it asks this application for ``/media/<id>/cover`` and this module answers
from a file on disk, or fetches the picture the first time (ADR 0005: no page loads anything from another host, so
the app works offline and a visit tells nobody it is a LibraryAssembler). A picture is looked up by the media's ISBN.
Nothing about the household leaves: the request carries an ISBN and the library's name and version.

* An audiobook with no ISBN of its own uses the cover of the ebook of the same work.
* A picture found is kept for good. A picture not found is remembered for a month, so a page of books without
  covers does not ask again on every visit.
* An outage, a rate limit or a switched-off provider is *not* remembered: the next visit asks again.
* Open Library is asked for one picture at a time and with a pause between, which keeps a page of fifty books
  inside its rate limit for lookups by ISBN.
"""
from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import current_app
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import datadir, version
from ..settings import service as settings
from .models import Media

BASE = "https://covers.openlibrary.org"
#: A cover bigger than this is not a cover.
MAX_BYTES = 1_500_000
#: A cover this small is a placeholder image, not a picture.
MIN_BYTES = 1_000
TIMEOUT_SECONDS = 8
#: How long "Open Library has none" is believed.
RETRY_AFTER = timedelta(days=30)
PAUSE_SECONDS = 0.7
EXTENSION_KEY = "cover_fetch"

#: Fetch a picture: its bytes, ``None`` when the service has none, or raise ``CoverUnavailable``.
Fetch = Callable[[str], "bytes | None"]


class CoverUnavailable(Exception):
    """The service did not answer or turned the request away. Not a "no", so it is never remembered."""


def _http_fetch(url: str) -> bytes | None:
    if not url.startswith(BASE + "/"):
        raise ValueError(f"not a cover address: {url!r}")
    request = urllib.request.Request(url, headers={"User-Agent": f"LibraryAssembler/{version.current().commit}",
                                                   "Accept": "image/jpeg"})
    try:
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # https only: see above
            if not (response.headers.get("Content-Type") or "").startswith("image/"):
                return None
            return response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise CoverUnavailable(f"it answered {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise CoverUnavailable("it could not be reached") from error


_lock = threading.Lock()
_last_request = 0.0


def _fetch(url: str) -> bytes | None:
    """One request at a time, a pause apart, whichever fetcher is in use."""
    global _last_request
    fetch: Fetch = current_app.extensions.get(EXTENSION_KEY, _http_fetch)
    with _lock:
        wait = _last_request + (PAUSE_SECONDS if fetch is _http_fetch else 0) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return fetch(url)
        finally:
            _last_request = time.monotonic()


def folder() -> Path:
    """Where covers are kept: ``covers`` in the data directory, owner only."""
    path = datadir.data_dir() / "covers"
    if not path.exists():
        path.mkdir(mode=datadir.PRIVATE_DIRECTORY, parents=True, exist_ok=True)
    return path


def isbn_of(media: Media) -> str | None:
    return next((item.value for item in media.identifiers if item.scheme == "isbn"), None)


def cover_isbn(session: Session, media: Media) -> str | None:
    """The ISBN whose cover stands for this media: its own, else that of the same work in the other format.

    An audiobook has no ISBN, but the ebook of the same work (they share ``Media.work``) does, and the picture on a
    book's cover is the one the household knows the audiobook by too.
    """
    own = isbn_of(media)
    if own is not None or not media.work:
        return own
    others = session.scalars(select(Media).where(Media.work == media.work, Media.id != media.id,
                                                 Media.merged_into_id.is_(None)).order_by(Media.id))
    return next((isbn for isbn in map(isbn_of, others) if isbn), None)


def _looks_like_a_picture(data: bytes) -> bool:
    return MIN_BYTES <= len(data) <= MAX_BYTES and data[:3] == b"\xff\xd8\xff"


def _is_fresh(marker: Path, now: datetime) -> bool:
    return now - datetime.fromtimestamp(marker.stat().st_mtime, tz=timezone.utc) < RETRY_AFTER


def cover_path(session: Session, media_id: int, *, now: datetime | None = None) -> Path | None:
    """The picture file for a media, fetched if it has never been tried; ``None`` when there is none (yet)."""
    media = session.get(Media, media_id)
    isbn = cover_isbn(session, media) if media is not None else None
    if isbn is None:
        return None
    now = now or datetime.now(timezone.utc)
    kept = folder() / f"{isbn}.jpg"
    if kept.exists():
        return kept
    none = folder() / f"{isbn}.none"
    if none.exists() and _is_fresh(none, now):
        return None
    if not settings.get(session, "open_library_enabled"):
        return None
    try:
        data = _fetch(f"{BASE}/b/isbn/{isbn}-M.jpg?default=false")
    except CoverUnavailable:
        return None
    if data is None or not _looks_like_a_picture(data):
        none.touch()
        return None
    scratch = kept.with_suffix(".part")
    scratch.write_bytes(data)
    os.replace(scratch, kept)
    none.unlink(missing_ok=True)
    return kept


__all__ = ["CoverUnavailable", "Fetch", "cover_isbn", "cover_path", "folder", "isbn_of"]
