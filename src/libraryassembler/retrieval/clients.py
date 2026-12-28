"""Download clients: one interface, two adapters (SABnzbd, qBittorrent) and a fake (spec 4.6, #201).

A grab hands a client a release's link and gets back a **handle**; the library asks the handle's **status** again and
again (every 30 seconds, by the grab ticket) and, when the work is over, asks the client to **remove** it. Everything a
client says is turned into a ``ClientStatus`` in the library's own words, so the grab logic never knows which client it
is talking to.

* SABnzbd (``/api``, ``mode=...``, the key in the query): the handle is the job's ``nzo_id``; a job is found in the
  queue, then in the history.
* qBittorrent (WebUI API v2: a login that gives a cookie, then form posts): every torrent the library adds carries a
  tag ``la-<token>``, which is the handle, so a torrent is found again however its hash was reached. A torrent
  whose state says it is only being **uploaded** (seeded) is ``downloaded``: the files are complete.
* ``FakeClient`` (``fake.py``) answers the same interface in memory, for the tests of everything above.

**Setup problems are not failures.** A client that cannot be reached or refuses the credentials raises
``ClientError(setup=True)``: the grab waits and is never blocklisted or counted (spec 4.6). What a client says about a
release itself (a refused NZB, a failed download) is a ``ClientStatus`` or a ``ClientError(setup=False)``.

Nothing here puts an address or a key in what it raises (``http.py``).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from ..library import roots
from ..library.kinds import MediaKind
from . import http
from .http import Transport, Unreachable
from .models import ClientType, DownloadClient

#: What the library says a download is. ``downloaded`` means every file is complete and can be read at ``path``.
QUEUED, DOWNLOADING, PAUSED, DOWNLOADED, FAILED, MISSING = (
    "queued", "downloading", "paused", "downloaded", "failed", "missing")


class ClientError(Exception):
    """A client did not do what was asked. ``setup`` says whether the cause is the setup (unreachable, refused
    credentials, a configuration refusal) and not the release: setup problems never blocklist and never count."""

    def __init__(self, message: str, *, setup: bool = True) -> None:
        super().__init__(message)
        self.setup = setup


@dataclass(frozen=True, slots=True)
class ClientStatus:
    """What a client says about one download."""

    state: str
    progress: float = 0.0  # 0 to 1
    name: str | None = None
    #: Where the finished download is, as the **client** sees it (a path mapping turns it into the library's).
    path: str | None = None
    size: int | None = None
    #: The client's own words about a failure, clipped.
    message: str | None = None
    #: Torrents: how the seeding stands, so the seed goal can be judged.
    ratio: float | None = None
    seeding_seconds: int | None = None
    #: Torrents: waiting for peers, or for metadata that has not arrived (the stall rule reads these).
    stalled: bool = False
    metadata_pending: bool = False
    last_activity: datetime | None = None


@dataclass(frozen=True, slots=True)
class ClientInfo:
    """What a test found out about a client."""

    version: str
    completed_folder: str | None
    category_ready: bool = True
    notes: tuple[str, ...] = ()


class Adapter(Protocol):
    """What the grab logic uses of a client."""

    def add(self, link: str, *, title: str, token: str) -> str: ...

    def status(self, handle: str) -> ClientStatus: ...

    def remove(self, handle: str, *, with_data: bool) -> None: ...

    def info(self) -> ClientInfo: ...


def _clip(text: Any, limit: int = 200) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _moment(seconds: Any) -> datetime | None:
    number = _number(seconds)
    return datetime.fromtimestamp(number, tz=timezone.utc) if number and number > 0 else None


def fetch_release(link: str, transport: Transport) -> tuple[str | None, bytes | None]:
    """What a release's link is: ``(magnet, None)`` or ``(None, the .torrent or .nzb file's bytes)``.

    The library fetches the file itself and hands the client the bytes. An indexer's link (Prowlarr's is on this
    machine's loopback, with Prowlarr's key in it) is often not reachable from the client, which may sit in a
    container or behind a VPN, and the client should not be given an indexer's key. A magnet link goes to the client
    as it is.
    """
    if link.startswith("magnet:"):
        return link, None
    if not link.lower().startswith(("http://", "https://")):
        raise ClientError("the release has no link the library can fetch", setup=False)
    try:
        response = transport("GET", link, {"Accept": "application/x-bittorrent, application/x-nzb, */*"}, None)
    except Unreachable as error:
        raise ClientError(f"the indexer's link could not be fetched: {error}") from None
    where = next((value for key, value in response.headers.items() if key.lower() == "location"), "")
    if 300 <= response.status < 400 and where.startswith("magnet:"):
        return where, None
    if response.status in (401, 403):
        raise ClientError("the indexer refused the library's request for the file")
    if response.status != 200 or not response.body:
        raise ClientError(f"the indexer's link answered HTTP {response.status}", setup=False)
    if response.body.lstrip()[:5].lower() in (b"<!doc", b"<html"):
        raise ClientError("the indexer's link gave a web page, not a file", setup=False)
    return None, response.body


# --- SABnzbd --------------------------------------------------------------------------------------------------------


class Sabnzbd:
    """SABnzbd's API: ``{url}/api?mode=...&output=json&apikey=...``."""

    def __init__(self, client: DownloadClient, transport: Transport = http.fetch) -> None:
        self.client, self._transport = client, transport
        self.base = client.url.rstrip("/") + "/api"

    def _get(self, _upload: tuple[str, bytes] | None = None, **params: Any) -> Any:
        query = {**params, "output": "json", **({"apikey": self.client.api_key} if self.client.api_key else {})}
        url = f"{self.base}?{urlencode(query)}"
        if not http.under(self.base, url):
            raise ClientError("its address could not be used")
        try:
            if _upload is None:
                response = self._transport("GET", url, {"Accept": "application/json"}, None)
            else:
                kind, body = _upload
                response = self._transport("POST", url, {"Accept": "application/json", "Content-Type": kind}, body)
        except Unreachable as error:
            raise ClientError(str(error)) from None
        if response.status in (401, 403):
            raise ClientError("it refused the API key")
        if response.status != 200:
            raise ClientError(f"it answered HTTP {response.status}")
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ClientError("it sent something that is not JSON; is the address SABnzbd's?") from None
        if isinstance(data, dict) and data.get("status") is False and data.get("error"):
            error = _clip(data["error"])
            raise ClientError(error, setup="key" in error.lower() or "api" in error.lower())
        return data

    def add(self, link: str, *, title: str, token: str) -> str:
        _, nzb = fetch_release(link, self._transport)
        if nzb is None:
            raise ClientError("an NZB is a file, not a magnet link", setup=False)
        upload = http.multipart({}, "name", f"{_clip(title, 80)}.nzb".replace('"', ""), nzb, "application/x-nzb")
        data = self._get(upload, mode="addfile", nzbname=_clip(title, 150), cat=self.client.category)
        ids = data.get("nzo_ids") if isinstance(data, dict) else None
        if not ids:
            raise ClientError("it took the link but made no job", setup=False)
        return str(ids[0])

    def status(self, handle: str) -> ClientStatus:
        queue = self._get(mode="queue")["queue"]
        for slot in queue.get("slots", []):
            if slot.get("nzo_id") == handle:
                paused = str(slot.get("status", "")).lower() == "paused"
                waiting = str(slot.get("status", "")).lower() in ("queued", "fetching", "grabbing", "propagating")
                percent = _number(slot.get("percentage")) or 0.0
                return ClientStatus(PAUSED if paused else QUEUED if waiting else DOWNLOADING, percent / 100,
                                    name=slot.get("filename"), size=int((_number(slot.get("mb")) or 0) * 1048576))
        history = self._get(mode="history", limit=200, category=self.client.category)["history"]
        for slot in history.get("slots", []):
            if slot.get("nzo_id") != handle:
                continue
            state = str(slot.get("status", "")).lower()
            if state == "completed":
                where = slot.get("storage") or slot.get("path")
                return ClientStatus(DOWNLOADED, 1.0, name=slot.get("name"), path=where, size=slot.get("bytes"))
            if state == "failed":
                return ClientStatus(FAILED, name=slot.get("name"), message=_clip(slot.get("fail_message") or "failed"))
            return ClientStatus(DOWNLOADING, 0.99, name=slot.get("name"))  # extracting, verifying, repairing, moving
        return ClientStatus(MISSING)

    def remove(self, handle: str, *, with_data: bool) -> None:
        flag = 1 if with_data else 0
        self._get(mode="queue", name="delete", value=handle, del_files=flag)
        self._get(mode="history", name="delete", value=handle, del_files=flag)

    def info(self) -> ClientInfo:
        version = self._get(mode="version").get("version", "unknown")
        config = self._get(mode="get_config", section="misc").get("config", {}).get("misc", {})
        complete = config.get("complete_dir")
        notes: list[str] = []
        ready = True
        try:
            cats = self._get(mode="get_cats").get("categories", [])
            ready = self.client.category in cats
            if not ready:
                try:
                    self._get(mode="set_config", section="categories", name=self.client.category, dir="")
                    ready = True
                    notes.append(f"Made the category “{self.client.category}” in SABnzbd.")
                except ClientError:
                    notes.append(f"SABnzbd has no category “{self.client.category}”; make it there so downloads are "
                                 "kept apart.")
        except ClientError:
            pass
        return ClientInfo(str(version), complete if isinstance(complete, str) and complete else None, ready,
                          tuple(notes))


# --- qBittorrent ----------------------------------------------------------------------------------------------------

_QBIT_DONE = {"uploading", "stalledup", "pausedup", "stoppedup", "queuedup", "forcedup", "checkingup"}
_QBIT_FAILED = {"error": "it reported an error", "missingfiles": "its files are missing"}
_QBIT_PAUSED = {"pauseddl", "stoppeddl"}
_QBIT_QUEUED = {"queueddl", "checkingresumedata"}


def _torrent_path(item: dict[str, Any]) -> str | None:
    """Where a finished torrent's own files are: the client's ``content_path``, or else its save path and its name.

    ``save_path`` alone is the folder every download goes into, so it is never the answer: taking it in would take in
    whatever else is there (#259). With neither a content path nor a name there is no path, and the grab waits.
    """
    content = item.get("content_path")
    if content:
        return str(content)
    folder, name = item.get("save_path"), item.get("name")
    if not folder or not name:
        return None
    separator = "\\" if "\\" in str(folder) and "/" not in str(folder) else "/"
    return str(folder).rstrip("/\\") + separator + str(name)


class Qbittorrent:
    """qBittorrent's WebUI API v2: a cookie from ``auth/login``, then form posts and plain GETs."""

    def __init__(self, client: DownloadClient, transport: Transport = http.fetch) -> None:
        self.client, self._transport = client, transport
        self.base = client.url.rstrip("/") + "/api/v2"
        self._cookie: str | None = None

    def _send(self, method: str, path: str, form: dict[str, Any] | None = None, *, retry: bool = True,
              upload: tuple[str, bytes] | None = None) -> http.Response:
        url = self.base + path
        headers = {"Referer": self.client.url.rstrip("/"), "Accept": "*/*"}
        body = None
        if upload is not None:
            headers["Content-Type"], body = upload
        elif form is not None:
            body = urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if self._cookie:
            headers["Cookie"] = self._cookie
        if not http.under(self.base, url):
            raise ClientError("its address could not be used")
        try:
            response = self._transport(method, url, headers, body)
        except Unreachable as error:
            raise ClientError(str(error)) from None
        if response.status == 403 and retry and path != "/auth/login":
            self._login()
            return self._send(method, path, form, retry=False, upload=upload)
        return response

    def _login(self) -> None:
        if not self.client.username and not self.client.password:
            return  # qBittorrent lets a client on a trusted address in without one
        form = {"username": self.client.username or "", "password": self.client.password or ""}
        response = self._send("POST", "/auth/login", form, retry=False)
        if response.status == 403:
            raise ClientError("it has banned this address for too many failed logins")
        # qBittorrent 4 answers 200 "Ok." (or "Fails."); 5 answers 204 with no body. Both set a session cookie, named
        # SID in one and QBT_SID_<port> in the other.
        if response.status not in (200, 204) or response.body.strip() == b"Fails.":
            raise ClientError("it refused the user name or password")
        cookie = next((value for key, value in response.headers.items() if key.lower() == "set-cookie"), "")
        match = re.search(r"(?:QBT_)?SID[A-Za-z0-9_]*=[^;,\s]+", cookie)
        self._cookie = match.group(0) if match else None

    def _json(self, path: str, form: dict[str, Any] | None = None) -> Any:
        if self._cookie is None:
            self._login()
        response = self._send("POST" if form is not None else "GET", path, form)
        if response.status in (401, 403):
            raise ClientError("it refused the user name or password")
        if response.status != 200:
            raise ClientError(f"it answered HTTP {response.status}")
        try:
            return json.loads(response.body.decode("utf-8")) if response.body.strip() else None
        except (ValueError, UnicodeDecodeError):
            raise ClientError("it sent something that is not JSON; is the address qBittorrent's?") from None

    def _torrent(self, handle: str) -> dict[str, Any] | None:
        found = self._json("/torrents/info?" + urlencode({"tag": handle}))
        return found[0] if isinstance(found, list) and found else None

    def add(self, link: str, *, title: str, token: str) -> str:
        tag = f"la-{token}"
        if self._cookie is None:
            self._login()
        magnet, torrent = fetch_release(link, self._transport)
        fields = {"category": self.client.category, "tags": tag}
        if magnet is not None:
            response = self._send("POST", "/torrents/add", {"urls": magnet, **fields})
        else:
            if not torrent.lstrip().startswith(b"d"):  # a .torrent file is a bencoded dictionary
                raise ClientError("the indexer's link did not give a torrent file", setup=False)
            upload = http.multipart(fields, "torrents", f"{_clip(title, 80)}.torrent".replace('"', ""), torrent,
                                    "application/x-bittorrent")
            response = self._send("POST", "/torrents/add", upload=upload)
        if response.status in (401, 403):
            raise ClientError("it refused the user name or password")
        if response.status != 200 or response.body.strip() == b"Fails.":
            raise ClientError("it did not accept the torrent", setup=False)
        return tag

    def status(self, handle: str) -> ClientStatus:
        item = self._torrent(handle)
        if item is None:
            return ClientStatus(MISSING)
        state = str(item.get("state", "")).lower()
        progress = _number(item.get("progress")) or 0.0
        common: dict[str, Any] = {
            "name": item.get("name"), "size": item.get("total_size") or item.get("size"),
            "ratio": _number(item.get("ratio")), "seeding_seconds": int(_number(item.get("seeding_time")) or 0),
            "last_activity": _moment(item.get("last_activity"))}
        if state in _QBIT_FAILED:
            return ClientStatus(FAILED, progress, message=_clip(_QBIT_FAILED[state]), **common)
        if state in _QBIT_DONE or (progress >= 1 and state not in ("moving", "checkingdl")):
            return ClientStatus(DOWNLOADED, 1.0, path=_torrent_path(item), **common)
        if state in _QBIT_PAUSED:
            return ClientStatus(PAUSED, progress, **common)
        if state in _QBIT_QUEUED:
            return ClientStatus(QUEUED, progress, **common)
        return ClientStatus(DOWNLOADING, progress, stalled=state == "stalleddl",
                            metadata_pending=state in ("metadl", "forcedmetadl"), **common)

    def remove(self, handle: str, *, with_data: bool) -> None:
        item = self._torrent(handle)
        if item is None:
            return
        self._json("/torrents/delete", {"hashes": item["hash"], "deleteFiles": "true" if with_data else "false"})

    def info(self) -> ClientInfo:
        self._login()
        response = self._send("GET", "/app/version")
        if response.status in (401, 403):
            raise ClientError("it refused the user name or password")
        if response.status != 200:
            raise ClientError(f"it answered HTTP {response.status}")
        version = response.body.decode("utf-8", "replace").strip().lstrip("v")
        preferences = self._json("/app/preferences") or {}
        notes: list[str] = []
        categories = self._json("/torrents/categories") or {}
        ready = self.client.category in categories
        if not ready:
            try:
                self._json("/torrents/createCategory", {"category": self.client.category, "savePath": ""})
                ready = True
                notes.append(f"Made the category “{self.client.category}” in qBittorrent.")
            except ClientError:
                notes.append(f"qBittorrent has no category “{self.client.category}”; make it there.")
        return ClientInfo(version, preferences.get("save_path"), ready, tuple(notes))


# --- choosing and testing -------------------------------------------------------------------------------------------

#: Tests replace this to hand the logic a fake instead of a real client: ``(client, transport) -> adapter``.
Factory = Any


def adapter_for(client: DownloadClient, transport: Transport = http.fetch) -> Adapter:
    """The adapter that talks to this client."""
    if client.type == ClientType.SABNZBD.value:
        return Sabnzbd(client, transport)
    return Qbittorrent(client, transport)


def library_path(client: DownloadClient, path: str | None) -> str | None:
    """The library's path for a path the client reported: through the client's mappings, or as it is when the client
    has none and the same path exists here (the client runs on this machine, or shares its mounts)."""
    from . import connections

    if not path:
        return None
    mapped = connections.map_path(client, path)
    if mapped is not None:
        return mapped
    return path if not client.mappings and Path(path).exists() else None


def test_client(session: Session, client: DownloadClient, *, transport: Transport = http.fetch):
    """The connection test (spec 4.6): reachable and its credentials accepted, the category is there, the completed
    folder is reachable through the mapping, and a warning when torrents would be copied rather than hardlinked."""
    from .connections import TestResult

    try:
        info = adapter_for(client, transport).info()
    except ClientError as error:
        return TestResult(False, "connection_client_unreachable", {"connection": client.name, "error": str(error)})
    notes = list(info.notes)
    if info.completed_folder is None:
        notes.append("The client did not say where finished downloads go, so that folder was not checked.")
    elif not (info.completed_folder.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", info.completed_folder)):
        notes.append(f"The client says finished downloads go to “{info.completed_folder}”, which is relative to its "
                     "own folder, so the library cannot check it. A finished job reports its full path, which the path "
                     "mapping turns into the library's; to have this checked, give the client a full path for it.")
    else:
        mapped = library_path(client, info.completed_folder)
        shown = mapped or info.completed_folder
        if mapped is None or not os.path.isdir(mapped) or not os.access(mapped, os.R_OK | os.X_OK):
            return TestResult(False, "connection_completed_folder_unreachable",
                              {"connection": client.name, "path": shown})
        if client.protocol.value == "torrent":
            notes.extend(_hardlink_warnings(session, mapped))
    return TestResult(True, warnings=tuple(notes))


def _hardlink_warnings(session: Session, folder: str) -> list[str]:
    """One warning for each kind whose root is on another filesystem than the completed folder."""
    warnings = []
    try:
        device = os.stat(folder).st_dev
    except OSError:
        return warnings
    for kind in MediaKind:
        root = roots.root_for(session, kind)
        if root is not None and root.exists() and os.stat(root).st_dev != device:
            warnings.append(f"Finished torrents are copied, not hardlinked, into the {kind.noun} root: the completed "
                            "folder is on another filesystem, so a torrent's files exist twice while it seeds.")
    return warnings


def register() -> None:
    """Make these the tests saving a client runs."""
    from . import connections

    for kind in ClientType:
        connections.register_tester(kind.value, lambda session, client: test_client(session, client))


__all__ = ["Adapter", "ClientError", "ClientInfo", "ClientStatus", "DOWNLOADED", "DOWNLOADING", "FAILED", "MISSING",
           "PAUSED", "QUEUED", "Qbittorrent", "Sabnzbd", "adapter_for", "library_path", "register", "test_client"]
