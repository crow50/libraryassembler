"""A download client that lives in memory, for the tests of everything that uses one (spec 4.6, #201).

It answers the same interface as the real adapters (``clients.Adapter``) and is driven by the test: add a job, then
say how it goes (``progress``, ``finish``, ``fail``, ``stall``, ``disappear``) and watch what the library does with it.
It is in the package, not in the tests, so the grab, page and API tickets can all use the one fake.
"""
from __future__ import annotations

from datetime import datetime

from .clients import (DOWNLOADED, DOWNLOADING, FAILED, MISSING, PAUSED, QUEUED, ClientError, ClientInfo,
                      ClientStatus)


class FakeClient:
    def __init__(self, *, completed_folder: str | None = "/downloads/complete", unreachable: str | None = None,
                 refuse_adds: str | None = None, refuse_is_setup: bool = False) -> None:
        self.completed_folder = completed_folder
        #: When set, every call fails as a setup problem with this message (a client that is down).
        self.unreachable = unreachable
        #: When set, adding is refused with this message (``refuse_is_setup`` says whether it is a setup problem).
        self.refuse_adds, self.refuse_is_setup = refuse_adds, refuse_is_setup
        self.jobs: dict[str, ClientStatus] = {}
        self.added: list[dict[str, str]] = []
        self.removed: list[tuple[str, bool]] = []
        self._count = 0

    def _up(self) -> None:
        if self.unreachable:
            raise ClientError(self.unreachable)

    def add(self, link: str, *, title: str, token: str) -> str:
        self._up()
        if self.refuse_adds:
            raise ClientError(self.refuse_adds, setup=self.refuse_is_setup)
        self._count += 1
        handle = f"fake-{self._count}"
        self.jobs[handle] = ClientStatus(QUEUED, name=title)
        self.added.append({"handle": handle, "link": link, "title": title, "token": token})
        return handle

    def status(self, handle: str) -> ClientStatus:
        self._up()
        return self.jobs.get(handle, ClientStatus(MISSING))

    def remove(self, handle: str, *, with_data: bool) -> None:
        self._up()
        self.removed.append((handle, with_data))
        self.jobs.pop(handle, None)

    def info(self) -> ClientInfo:
        self._up()
        return ClientInfo("fake", self.completed_folder)

    # --- the test's side ---

    def progress(self, handle: str, fraction: float) -> None:
        old = self.jobs[handle]
        self.jobs[handle] = ClientStatus(DOWNLOADING, fraction, name=old.name, size=old.size)

    def pause(self, handle: str) -> None:
        old = self.jobs[handle]
        self.jobs[handle] = ClientStatus(PAUSED, old.progress, name=old.name)

    def finish(self, handle: str, path: str, *, ratio: float | None = None, seeding_seconds: int | None = None,
               size: int | None = None) -> None:
        old = self.jobs[handle]
        self.jobs[handle] = ClientStatus(DOWNLOADED, 1.0, name=old.name, path=path, size=size, ratio=ratio,
                                         seeding_seconds=seeding_seconds)

    def fail(self, handle: str, message: str = "it failed") -> None:
        old = self.jobs[handle]
        self.jobs[handle] = ClientStatus(FAILED, old.progress, name=old.name, message=message)

    def stall(self, handle: str, *, last_activity: datetime | None = None, metadata_pending: bool = False) -> None:
        old = self.jobs[handle]
        self.jobs[handle] = ClientStatus(DOWNLOADING, old.progress, name=old.name, stalled=True,
                                         metadata_pending=metadata_pending, last_activity=last_activity)

    def disappear(self, handle: str) -> None:
        self.jobs.pop(handle, None)


__all__ = ["FakeClient"]
