"""The OpenAPI document of /api/v1, generated from the routes and their Pydantic models with spectree.

Only routes decorated with ``spec.validate`` are in the document (strict mode), so a route that forgot its
decorator is missing from it and the in-step test (``tests/test_api_v1.py``) fails. Spectree's own documentation
pages load their scripts from a CDN, which ADR 0005 forbids; none is registered, and only the JSON is served.
"""
from __future__ import annotations

from typing import Any

from spectree import SpecTree

from .schemas import ProblemDetails

#: Every API route lives under this prefix, below the base URL's sub-path (docs/api.md).
PREFIX = "/api/v1"


def _refuse_bad_request(request: Any, response: Any, error: Exception | None, instance: Any, adapter: Any) -> None:
    """A request that does not match its model is answered as problem details, not as spectree's own JSON."""
    if error is not None:
        from .problems import InvalidRequest, validation_errors

        raise InvalidRequest(validation_errors(adapter.validation_errors(error)))


def _refuse_bad_response(request: Any, response: Any, error: Exception | None, instance: Any, adapter: Any) -> None:
    """A response that does not match its model is the library's mistake: a 500, never sent half-right."""
    if error is not None:
        raise RuntimeError(f"a response did not match its model: {adapter.validation_errors(error)}")


spec = SpecTree(
    "flask",
    title="LibraryAssembler API",
    version="v1",
    description="The versioned JSON API of a household's LibraryAssembler (ADR 0009).",
    mode="strict",
    page_templates={},
    validation_error_status=400,
    validation_error_model=ProblemDetails,
    before=_refuse_bad_request,
    after=_refuse_bad_response,
)


def reset() -> None:
    """Drop the cached document so the next request builds it from the routes that exist now.

    Spectree builds the document once and keeps it, but every application brings its own routes. A private
    attribute is all spectree offers for this; ``tests/test_api_v1.py`` fails if a spectree upgrade changes it.
    """
    spec.__dict__.pop("_spec", None)


__all__ = ["PREFIX", "reset", "spec"]
