"""The Pydantic models the API's routes use. They define the OpenAPI document, and later the MCP tools' inputs."""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class HealthResponse(BaseModel):
    status: str = Field(description="ok when the library answers and its database does")
    version: str = Field(description="The running version: the commit's date and short id, or unknown")


class ProblemDetails(BaseModel):
    """A refusal or an error, as RFC 9457 problem details (``application/problem+json``).

    A refusal also carries the reason code from the closed list (``reasons.py``) and the details it declares.
    """

    type: str = Field(description="urn:libraryassembler:reason:<code> for a refusal, else about:blank")
    title: str = Field(description="The HTTP status phrase")
    status: int
    detail: str = Field(description="A sentence for a person, built from the reason and its details")
    reason: str | None = Field(default=None, description="The reason code, for a refusal")
    details: dict[str, Any] | None = Field(default=None, description="The details the reason declares")
    errors: list[dict[str, Any]] | None = Field(default=None, description="What was wrong with the request")


class PageParams(BaseModel):
    """The query every list takes: how many items, and where to carry on from."""

    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Items per page, 1 to 200")
    cursor: str | None = Field(default=None, description="The next_cursor of the previous page; opaque")


Item = TypeVar("Item")


class Page(BaseModel, Generic[Item]):
    items: list[Item]
    next_cursor: str | None = Field(default=None, description="Pass as cursor for the next page; null on the last")


class MemberOut(BaseModel):
    name: str
    role: str = Field(description="admin or member; the role the key acts with, as it is now")


class KeyOut(BaseModel):
    key_id: str = Field(description="The 8 characters after la_, which identify the key. Never the key itself")
    label: str
    scope: str = Field(description="read_only or read_write")
    expires_at: str | None = Field(default=None, description="When the key stops working, UTC; null for never")


class MeResponse(BaseModel):
    """Who the call is made as: the member and the key."""

    member: MemberOut
    key: KeyOut
