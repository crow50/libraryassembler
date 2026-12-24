"""The one real HTTP GET every metadata provider uses (spec 4.4, #142, #163).

Paced (one request a second across threads), time-limited, saying who is asking (the library's name and version and
nothing about the household), and refusing any address that is not the provider's own, so no value can turn a request
into a ``file://`` or another host's. A 404 is "the service does not know it"; anything else that goes wrong is
``ProviderUnavailable``, which is an outage and not a failure.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .providers import ProviderUnavailable

#: How long a request may take before the service counts as not answering.
TIMEOUT_SECONDS = 10

#: Fetch a URL and give back the decoded JSON, ``None`` for a 404, or raise ``ProviderUnavailable``.
Fetch = Callable[[str], Any]


class Pacer:
    """Keeps requests at least ``interval`` seconds apart, across threads."""

    def __init__(self, interval: float = 1.0, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.interval, self._clock, self._sleep = interval, clock, sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if now < self._next:
                self._sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


def make_fetch(name: str, base: str, user_agent: str, pacer: Pacer | None = None) -> Fetch:
    """A paced GET of addresses under ``base`` for the provider called ``name``."""
    pacer = pacer or Pacer()

    def fetch(url: str) -> Any:
        # Every URL is built by the provider from its base and encoded values; this refuses anything else.
        if not url.startswith(base + "/"):
            raise ValueError(f"not an {name} address: {url!r}")
        pacer.wait()
        request = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": "application/json"})
        try:
            # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # https only: see above
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise ProviderUnavailable(name, f"it answered {error.code}") from error
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            raise ProviderUnavailable(name, "it could not be reached or sent something unreadable") from error

    return fetch


__all__ = ["Fetch", "Pacer", "TIMEOUT_SECONDS", "make_fetch"]
