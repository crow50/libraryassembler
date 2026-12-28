"""Cover pictures for media, from the file itself, a member's upload or Open Library, kept in the data directory.

**Which one** (#266, decided in #26): a member's choice wins (a revision of the media's ``cover`` field, so it shows in
History and can be taken back); with no choice, the cover embedded in the file comes first, then Open Library's.
An uploaded picture is checked to be a JPEG, PNG or WebP picture by its first bytes (never by its name) and is limited
to 5 MB; it is kept in the data directory beside the fetched ones, and is served from there.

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
#: An uploaded picture may be bigger than a fetched thumbnail, but not by much.
MAX_UPLOAD = 5_000_000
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


def kind_of(data: bytes) -> str | None:
    """``jpg``, ``png`` or ``webp`` when the bytes begin like that picture, else ``None``. The name never counts."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _looks_like_a_picture(data: bytes) -> bool:
    return MIN_BYTES <= len(data) <= MAX_BYTES and data[:3] == b"\xff\xd8\xff"


def _is_fresh(marker: Path, now: datetime) -> bool:
    return now - datetime.fromtimestamp(marker.stat().st_mtime, tz=timezone.utc) < RETRY_AFTER


def _provider_cover(session: Session, media_id: int, *, now: datetime | None = None) -> Path | None:
    """Open Library's picture for a media, fetched if it has never been tried; ``None`` when there is none (yet)."""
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


# --- the file's own cover ---------------------------------------------------------------------------------------------

#: Names a picture beside a book or in an audiobook's folder goes by, best first.
_FOLDER_NAMES = ("cover", "folder", "front")
_MAX_EMBEDDED = 8_000_000


def _epub_cover(path: Path) -> bytes | None:
    """The picture an EPUB's package document names as its cover, or ``None``."""
    import zipfile
    from posixpath import dirname, join, normpath
    from xml.etree import ElementTree

    ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container", "o": "http://www.idpf.org/2007/opf"}
    try:
        with zipfile.ZipFile(path) as book:
            container = ElementTree.fromstring(book.read("META-INF/container.xml"))
            rootfile = container.find(".//c:rootfile", ns)
            package = rootfile.get("full-path") if rootfile is not None else None
            if not package or book.getinfo(package).file_size > 2_000_000:
                return None
            opf = ElementTree.fromstring(book.read(package))
            manifest = {item.get("id"): item for item in opf.findall(".//o:manifest/o:item", ns)}
            named = next((meta.get("content") for meta in opf.findall(".//o:metadata/o:meta", ns)
                          if meta.get("name") == "cover"), None)
            item = manifest.get(named)  # not "or": an element with no children is falsy
            if item is None:
                item = next((one for one in manifest.values()
                             if "cover-image" in (one.get("properties") or "").split()), None)
            if item is None or not (item.get("media-type") or "").startswith("image/"):
                return None
            member = normpath(join(dirname(package), item.get("href", "")))
            if book.getinfo(member).file_size > _MAX_EMBEDDED:
                return None
            return book.read(member)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, ValueError, AttributeError):
        return None


def _audio_cover(path: Path) -> bytes | None:
    """The picture inside an audio file's tags (ID3 attached picture, MP4 cover), or ``None``."""
    try:
        import mutagen

        found = mutagen.File(path)
        if found is None:
            return None
        if getattr(found, "tags", None) is not None and hasattr(found.tags, "getall"):
            for picture in found.tags.getall("APIC"):
                return bytes(picture.data)
        covers = (found.tags or {}).get("covr") if getattr(found, "tags", None) is not None else None
        if covers:
            return bytes(covers[0])
        if getattr(found, "pictures", None):
            return bytes(found.pictures[0].data)
    except Exception:  # noqa: BLE001 - a damaged tag is no cover, not a failure of the page
        return None
    return None


def _folder_picture(folder_path: Path) -> bytes | None:
    for name in _FOLDER_NAMES:
        for extension in ("jpg", "jpeg", "png", "webp"):
            candidate = folder_path / f"{name}.{extension}"
            if candidate.is_file() and candidate.stat().st_size <= _MAX_EMBEDDED:
                return candidate.read_bytes()
    return None


def _embedded_bytes(session: Session, media: Media) -> bytes | None:
    from . import roots
    from .kinds import MediaKind

    root = roots.root_for(session, MediaKind(media.kind))
    if root is None:
        return None
    for copy in media.copies:
        folder_path = root / (copy.folder or "")
        for part in copy.parts:
            path = folder_path / part.path
            found = _epub_cover(path) if path.suffix.casefold() == ".epub" else _audio_cover(path)
            if found is not None and kind_of(found) is not None:
                return found
        found = _folder_picture(folder_path) if copy.folder else None
        if found is not None and kind_of(found) is not None:
            return found
    return None


def _kept(media_id: int, name: str) -> Path | None:
    return next(iter(sorted(folder().glob(f"{name}-{media_id}.*"))), None)


def embedded_cover(session: Session, media_id: int) -> Path | None:
    """The cover that is in the media's own files (an EPUB's, a tag's, a picture in the folder), kept in the data
    directory once found; ``None`` when the files have none."""
    media = session.get(Media, media_id)
    if media is None:
        return None
    kept = _kept(media_id, "embedded")
    if kept is not None:
        return kept
    data = _embedded_bytes(session, media)
    if data is None:
        return None
    return _store(media_id, "embedded", data)


def _store(media_id: int, name: str, data: bytes) -> Path:
    for old in folder().glob(f"{name}-{media_id}.*"):
        old.unlink(missing_ok=True)
    target = folder() / f"{name}-{media_id}.{kind_of(data)}"
    scratch = target.with_suffix(".part")
    scratch.write_bytes(data)
    os.replace(scratch, target)
    return target


# --- choosing ---------------------------------------------------------------------------------------------------------


def chosen(session: Session, media_id: int) -> str | None:
    """What a member chose for the cover: ``embedded``, ``provider`` or ``upload:<id>``; ``None`` when nobody did."""
    from ..provenance.history import latest_value

    latest = latest_value(session, media_id, "cover")
    value = (latest.attributes or {}).get("value") if latest is not None else None
    return value or None


def candidates(session: Session, media: Media) -> dict[str, bool]:
    """Which covers can be chosen for a media now."""
    return {"embedded": embedded_cover(session, media.id) is not None,
            "provider": cover_isbn(session, media) is not None and bool(settings.get(session, "open_library_enabled")),
            "upload": _kept(media.id, "upload") is not None}


def upload(session: Session, acting, media_id: int, data: bytes) -> Media:
    """A member's own picture: checked to be a picture, kept, and chosen as the cover (a revision, so it shows in
    History and can be taken back). ``Refusal`` (``cover_invalid``) for anything else, before anything is kept."""
    import hashlib

    from ..refusal import Refusal
    from . import fields
    from . import media as media_service

    media = media_service.get(session, media_id)
    if not data:
        raise Refusal("cover_invalid", {"problem": "is empty"})
    if len(data) > MAX_UPLOAD:
        raise Refusal("cover_invalid", {"problem": f"is bigger than {MAX_UPLOAD // 1_000_000} MB"})
    if len(data) < MIN_BYTES or kind_of(data) is None:
        raise Refusal("cover_invalid", {"problem": "is not a JPEG, PNG or WebP picture"})
    token = hashlib.sha256(data).hexdigest()[:12]
    _store(media.id, "upload", data)
    return fields.edit(session, acting, media.id, {"cover": f"upload:{token}"})


def choose(session: Session, acting, media_id: int, source: str) -> Media:
    """Choose the embedded cover or the provider's. ``Refusal`` (``cover_not_available``) when the media has none."""
    from ..refusal import Refusal
    from . import fields
    from . import media as media_service

    media = media_service.get(session, media_id)
    if source not in ("embedded", "provider") or not candidates(session, media).get(source):
        raise Refusal("cover_not_available", {"source": source, "title": media.title})
    return fields.edit(session, acting, media.id, {"cover": source})


def cover_path(session: Session, media_id: int, *, now: datetime | None = None) -> Path | None:
    """The picture for a media: the one a member chose, else the file's own, else Open Library's; ``None`` if none."""
    choice = chosen(session, media_id)
    if choice is not None and choice.startswith("upload:"):
        kept = _kept(media_id, "upload")
        if kept is not None:
            return kept
    if choice == "provider":
        return _provider_cover(session, media_id, now=now)
    embedded = embedded_cover(session, media_id)
    return embedded if embedded is not None else _provider_cover(session, media_id, now=now)


__all__ = ["CoverUnavailable", "Fetch", "candidates", "choose", "chosen", "cover_isbn", "cover_path",
           "embedded_cover", "folder", "isbn_of", "kind_of", "upload"]
