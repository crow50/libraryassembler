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


class IdentifierIn(BaseModel):
    scheme: str = Field(description="isbn, asin, openlibrary or hardcover")
    value: str = Field(description="As the person has it; the library keeps it in one normal form")


class IdentifierOut(BaseModel):
    scheme: str
    value: str = Field(description="In the scheme's normal form (an ISBN is always an ISBN-13 without hyphens)")


class CopyOut(BaseModel):
    id: int
    format: str
    state: str


class MediaIn(BaseModel):
    """What a media is made with. Only the kind and title are required."""

    kind: str = Field(description="book or audiobook")
    title: str
    authors: list[str] = Field(default_factory=list, description="Author names, in order")
    description: str | None = None
    identifiers: list[IdentifierIn] = Field(default_factory=list)
    wanted: bool = Field(default=False, description="The household wants a copy; this starts nothing by itself")


class MediaPatch(BaseModel):
    """The fields to change; a field left out is left alone, and a description of null clears it."""

    title: str | None = None
    authors: list[str] | None = None
    description: str | None = None
    wanted: bool | None = None


class MediaListQuery(PageParams):
    kind: str | None = Field(default=None, description="Only this kind: book or audiobook")


class MediaOut(BaseModel):
    id: int
    kind: str
    title: str
    authors: list[str]
    description: str | None
    wanted: bool
    unverified: bool = Field(description="No metadata provider has confirmed the title and authors yet")
    held: bool = Field(description="At least one copy is held")
    identifiers: list[IdentifierOut]
    copies: list[CopyOut]


class MediaPage(Page[MediaOut]):
    """One page of media."""
