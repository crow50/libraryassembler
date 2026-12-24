"""Refusals and errors as RFC 9457 problem details (docs/api.md).

A refusal carries a reason code from the closed list and the details it declares, and its sentence as ``detail``.
Anything else that goes wrong under /api/v1 (a path that is not there, a bad query, a crash) is a problem document
too, so a client never has to parse an HTML error page.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from flask import Flask, Response, request
from werkzeug.exceptions import HTTPException

from ..refusal import STATUS_FOR_REASON, Refusal
from .spec import PREFIX

CONTENT_TYPE = "application/problem+json"

#: Headers of an HTTP error that mean something to a client (a 405 says which methods are allowed).
_CARRIED_HEADERS = {"Allow", "Retry-After", "WWW-Authenticate"}


class ApiRefusal(Refusal):
    """Refuse the request, with a reason from the closed list.

    Raise it from a route or a service; the handler turns it into the problem document. A plain ``Refusal`` raised by
    a service is answered the same way.
    """


class InvalidRequest(Exception):
    """The request does not match the API's schema (a bad query, body or cursor). Not a refusal: no reason code."""

    def __init__(self, errors: list[Mapping[str, Any]], detail: str = "The request does not match the API.") -> None:
        self.errors = [dict(error) for error in errors]
        self.detail = detail
        super().__init__(detail)


def _title(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:  # pragma: no cover - a status outside the standard ones
        return "Error"


def problem_response(status: int, detail: str, *, code: str | None = None, details: Mapping | None = None,
                     errors: list | None = None, headers: Mapping[str, str] | None = None) -> Response:
    body: dict[str, Any] = {
        "type": f"urn:libraryassembler:reason:{code}" if code else "about:blank",
        "title": _title(status),
        "status": status,
        "detail": detail,
    }
    if code:
        body["reason"] = code
        body["details"] = dict(details or {})
    if errors:
        body["errors"] = errors
    response = Response(_dumps(body), status=status, mimetype=CONTENT_TYPE)
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response


def _dumps(body: Mapping[str, Any]) -> str:
    return json.dumps(body, default=str, separators=(",", ":")) + "\n"


def _is_api_request() -> bool:
    return request.path == PREFIX or request.path.startswith(PREFIX + "/")


def validation_errors(errors: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What a client needs to fix a request: where, what and which rule. Not the input, which may hold a secret."""
    return [{"loc": list(error.get("loc", ())), "msg": error.get("msg", ""), "type": error.get("type", "")}
            for error in errors]


def init_app(app: Flask) -> None:
    from ..metadata.providers import ProviderUnavailable  # here, not at the top: the metadata package imports the API

    @app.errorhandler(Refusal)
    def refusal(error: Refusal):
        if not isinstance(error, ApiRefusal) and not _is_api_request():
            from ..ui import page_refusal  # a page, not the API: said as a page (imported here, ui is above api)

            return page_refusal(error)
        headers = {}
        if error.code in ("api_rate_limited", "attempts_slowed"):
            headers["Retry-After"] = str(int(error.details["retry_after"]))
        if error.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return problem_response(error.status, error.detail, code=error.code, details=error.details, headers=headers)

    @app.errorhandler(ProviderUnavailable)
    def unavailable(error: ProviderUnavailable):
        """A metadata service did not answer: not the library's failure and not a refusal, so no reason code."""
        if not _is_api_request():
            raise error
        return problem_response(503, str(error), headers={"Retry-After": "300"})

    @app.errorhandler(InvalidRequest)
    def invalid(error: InvalidRequest) -> Response:
        return problem_response(400, error.detail, errors=error.errors)

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException):
        if not _is_api_request():
            return error
        status = error.code or 500
        carried = {name: value for name, value in error.get_headers() if name in _CARRIED_HEADERS}
        return problem_response(status, error.description or _title(status), headers=carried)

    @app.errorhandler(Exception)
    def crash(error: Exception):
        if not _is_api_request():
            raise error
        app.logger.exception("Unhandled error in %s", request.path)
        return problem_response(500, "The library hit an error it could not handle.")


__all__ = ["ApiRefusal", "CONTENT_TYPE", "InvalidRequest", "STATUS_FOR_REASON", "init_app", "problem_response",
           "validation_errors"]
