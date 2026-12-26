"""The one HTTP GET and POST retrieval uses to talk to an indexer, Prowlarr or a download client (spec 4.6, #200).

Time-limited, saying who is asking (the library's name and version and nothing about the household), refusing any
address that is not under the base it was given (so no stored value can turn a request into another host's), never
following a redirect (an answer that redirects is reported, with where to, so the admin fixes the address), and
reading at most ``MAX_BYTES``. A failure is an ``Unreachable`` that says what happened **without the address or any
key in it**: keys travel in query strings, and what is raised is shown on pages and recorded.
"""
from __future__ import annotations

import secrets
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from .. import version

TIMEOUT_SECONDS = 15
MAX_BYTES = 8 * 1024 * 1024


class Unreachable(Exception):
    """The service did not answer in a usable way: not reachable, too slow, a redirect, or too much to read."""


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


#: ``(method, url, headers, body) -> Response``: injected in tests; ``fetch`` is the real one.
Transport = Callable[[str, str, Mapping[str, str], bytes | None], Response]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def user_agent() -> str:
    return f"LibraryAssembler/{version.current().text}"


def fetch(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> Response:
    """The real transport. The caller has already checked the address is under its base."""
    request = urllib.request.Request(url, data=body, method=method,
                                     headers={"User-Agent": user_agent(), **dict(headers)})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:  # the base was checked by the caller
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise Unreachable("it sent more than the library will read")
            return Response(response.status, data, dict(response.headers.items()))
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            where = error.headers.get("Location", "") if error.headers else ""
            if where.startswith("magnet:"):  # an indexer's download address that turns out to be a magnet link
                return Response(error.code, b"", {"Location": where})
            raise Unreachable(f"it redirects (HTTP {error.code}); use the address it redirects to") from None
        try:
            data = error.read(MAX_BYTES + 1)[:MAX_BYTES]
        except OSError:
            data = b""
        return Response(error.code, data, dict(error.headers.items()) if error.headers else {})
    except TimeoutError:
        raise Unreachable("it did not answer in time") from None
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", None)
        raise Unreachable("it could not be reached" + (f" ({type(reason).__name__})" if reason else "")) from None
    except (OSError, ValueError):
        raise Unreachable("it could not be reached or sent something unreadable") from None


def multipart(fields: Mapping[str, str], file_field: str, filename: str, content: bytes,
              content_type: str = "application/octet-stream") -> tuple[str, bytes]:
    """A ``multipart/form-data`` body of text fields and one file: ``(Content-Type header, body)``."""
    boundary = "----la" + secrets.token_hex(16)
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
             for name, value in fields.items()]
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                  f"Content-Type: {content_type}\r\n\r\n").encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


def under(base: str, url: str) -> bool:
    """Whether ``url`` is ``base`` itself or something below it (never merely a longer host name)."""
    return url == base or url.startswith(base.rstrip("/") + "/") or url.startswith(base.rstrip("/") + "?")


__all__ = ["MAX_BYTES", "Response", "TIMEOUT_SECONDS", "Transport", "Unreachable", "fetch", "multipart", "under",
           "user_agent"]
