"""The tools and resources the MCP server offers (spec 4.16, ADR 0009).

A small set shaped around what an agent is asked to do, not one per endpoint. Each tool is a thin call to the function
the API builds its answer with (``api/*.py``), so the two cannot disagree, and each refusal comes back as the same
reason code and sentence the API gives. A tool that changes anything needs a read-write key, as the API does; the
service layer applies the member's role.

**Left out on purpose (spec rule 9, ADR 0009):** replace, remove a copy, merge, undo, adoption, settings and
connections. An agent acts without a person reading each step, so nothing destructive and nothing that changes how the
library is set up is offered, and a release the library rejected cannot be forced. ``tests/test_mcp_server.py`` fails
if a tool of that kind is added. The review queue can be listed; answering an item waits for the review screen, which
is not built yet (spec section 11).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import anyio
from flask import Flask
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..api import arrivals as arrivals_api
from ..api import finding as finding_api
from ..api import follows as follows_api
from ..api import history as history_api
from ..api import media as media_api
from ..api import retrieval as retrieval_api
from ..api import review as review_api
from ..api.schemas import GrabIn, PageParams, RequestIn, ReviewEnterIn, ReviewLeaveIn
from ..database import session_scope
from ..ingestion import service as ingestion
from ..library import browse
from ..members.keys import Scope
from ..members.service import Acting
from ..provenance.history import field_origin as origin_of
from ..provenance.history import media_history
from ..refusal import Refusal
from .auth import CALLER

#: Names of the tools that only read, and of those that change something (and so need a read-write key).
READ_TOOLS = ("search_library", "get_media", "field_origin", "search_works", "list_wanted", "list_review",
              "list_activity", "list_follow_suggestions", "get_health", "get_review_item")
WRITE_TOOLS = ("request_title", "search_releases", "pick_release", "accept_follow_suggestion",
               "dismiss_follow_suggestion", "resolve_review_item")
RESOURCES = ("library://summary", "library://health")
#: What an agent must never be offered. A tool whose name holds one of these words is a bug.
LEFT_OUT = ("replace", "remove", "delete", "merge", "undo", "restore", "adopt", "adoption", "setting", "connection",
            "force", "password", "member", "key")

Body = Callable[[Session, Acting], "BaseModel | dict[str, Any]"]


def _plain(answer: BaseModel | dict[str, Any]) -> dict[str, Any]:
    return answer.model_dump(mode="json") if isinstance(answer, BaseModel) else answer


async def _call(app: Flask, body: Body, *, change: bool = False) -> dict[str, Any]:
    """Run ``body`` as the caller of this request, in a thread (the database and the indexers are slow), and turn a
    refusal into a tool error carrying its reason code and sentence."""
    caller = CALLER.get()
    if caller is None:  # the layer in front of the handler always sets it; this is a belt for a mistaken mount
        raise ToolError("api_key_missing: This needs an API key.")

    def work() -> dict[str, Any]:
        with app.app_context(), session_scope(app) as session:
            if change and not caller.may_change():
                refusal = Refusal("api_scope_too_small", {"key_id": caller.key_id, "scope": caller.scope.words,
                                                          "required": Scope.READ_WRITE.words})
                raise refusal
            return _plain(body(session, caller.acting))

    try:
        return await anyio.to_thread.run_sync(work)
    except Refusal as refusal:
        raise ToolError(f"{refusal.code}: {refusal.detail}") from refusal


def register(server: MCPServer, app: Flask) -> None:
    """Put every tool and resource on ``server``."""

    def read(name: str, description: str):
        return server.tool(name=name, description=description, annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False))

    def write(name: str, description: str):
        return server.tool(name=name, description=description, annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False))

    # --- reading -----------------------------------------------------------------------------------------------

    @read("search_library", "Search the library's books and audiobooks by title, author or series (every word has to "
          "match). `kind` is book or audiobook; leave it out for books. Twenty-five to a page.")
    async def search_library(query: str = "", kind: str = "book", page: int = 1) -> dict[str, Any]:
        def body(session: Session, acting: Acting):
            found = browse.browse(session, kind, query=query, page=page)
            return {"page": found.page, "pages": found.pages, "total": found.total, "items": [
                {"id": row.id, "kind": row.kind, "title": row.title, "authors": row.authors, "series": row.series,
                 "held": row.held, "wanted": row.wanted} for row in found.rows]}
        return await _call(app, body)

    @read("get_media", "One book or audiobook with its identifiers, copies, what truth discovery chose for each field "
          "and its recent History (who changed what, and through which key).")
    async def get_media(media_id: int, history_limit: int = 15) -> dict[str, Any]:
        def body(session: Session, acting: Acting):
            answer = media_api.one(session, media_id).model_dump(mode="json")
            page = media_history(session, media_id, PageParams(limit=max(1, min(history_limit, 50))))
            answer["history"] = [history_api.render(item).model_dump(mode="json") for item in page.items]
            return answer
        return await _call(app, body)

    @read("field_origin", "Where one field of a book (title, authors, description, narrators, publisher, year, "
          "runtime_seconds, series) got its current value: who or what supplied it, and what it was derived from.")
    async def field_origin(media_id: int, field: str) -> dict[str, Any]:
        def body(session: Session, acting: Acting):
            found = origin_of(session, media_id, field)
            if found is None:
                raise Refusal("media_field_invalid", {"field": field})
            return _origin(found)
        return await _call(app, body)

    @read("search_works", "The Add page's search: a title, author, series, ISBN or ASIN. Works in a series come "
          "grouped in reading order, then single works, then collections; each says what the library has of it as an "
          "ebook and as an audiobook. Use it before request_title to find the right edition.")
    async def search_works(query: str, refresh: bool = False) -> dict[str, Any]:
        return await _call(app, lambda session, acting: finding_api.search(session, acting, query, refresh))

    @read("list_wanted", "What the household wants, each with where it stands: searching, downloading, waiting, "
          "needs attention (and why), held.")
    async def list_wanted(limit: int = 50, cursor: str | None = None) -> dict[str, Any]:
        return await _call(app, lambda session, acting: retrieval_api.wanted_list(
            session, PageParams(limit=max(1, min(limit, 200)), cursor=cursor)))

    @read("list_review", "Items that need a person: in review (with the reason each waits) or failed, newest first. "
          "Use get_review_item to see one with its evidence and candidates, and resolve_review_item to decide it.")
    async def list_review() -> dict[str, Any]:
        return await _call(app, lambda session, acting: {"items": [
            arrivals_api.render_item(item).model_dump(mode="json") for item in ingestion.waiting(session)]})

    @read("get_review_item", "One item waiting in review with what its files say and up to three candidate records, "
          "each field judged against the file (agrees, differs, or the file says nothing). No candidate is "
          "preselected. Give `query` to search the services for other text.")
    async def get_review_item(item_id: int, query: str | None = None) -> dict[str, Any]:
        return await _call(app, lambda session, acting: review_api.one(session, acting, item_id, query))

    @read("list_activity", "Recent arrivals, newest first, each with its items, their state and the reason one waits "
          "or failed.")
    async def list_activity(limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
        return await _call(app, lambda session, acting: arrivals_api.listing(
            session, PageParams(limit=max(1, min(limit, 200)), cursor=cursor)))

    @read("list_follow_suggestions", "Every suggestion waiting for an answer, of every follow.")
    async def list_follow_suggestions() -> dict[str, Any]:
        return await _call(app, lambda session, acting: follows_api.suggestions(session))

    @read("get_health", "Every indexer, download client, Prowlarr, metadata provider and notification target with its "
          "state and the reason it is not well. No key or password is ever in it.")
    async def get_health() -> dict[str, Any]:
        return await _call(app, lambda session, acting: retrieval_api.connections_health(session))

    # --- changing (a read-write key) ---------------------------------------------------------------------------

    @write("request_title", "Ask for a work as `book`, `audiobook` or both (formats). Search first with search_works "
           "and pass the result's own fields (title, authors, work, isbn, asin, series, series_position, "
           "series_key). Each format becomes its own media on the same work and is marked wanted; one the library "
           "holds is never wanted again. The library then searches for it by itself.")
    async def request_title(title: str, formats: list[str], authors: list[str] | None = None, work: str | None = None,
                            isbn: str | None = None, asin: str | None = None, series: str | None = None,
                            series_position: float | None = None, series_key: str | None = None) -> dict[str, Any]:
        wanted_body = RequestIn(title=title, authors=authors or [], formats=formats, work=work, isbn=isbn, asin=asin,
                                series=series, series_position=series_position, series_key=series_key)
        return await _call(app, lambda session, acting: retrieval_api.request(session, acting, wanted_body),
                           change=True)

    @write("search_releases", "Interactive search for a media (slow: it waits for the indexers). Accepted releases "
           "come first, best first; each rejected one carries the reason the library turned it down.")
    async def search_releases(media_id: int) -> dict[str, Any]:
        return await _call(app, lambda session, acting: retrieval_api.search(session, acting, media_id), change=True)

    @write("pick_release", "Hand a release from search_releases to the download client. A release the library "
           "rejected is refused with its reason; an agent cannot override the rules.")
    async def pick_release(media_id: int, release_id: int) -> dict[str, Any]:
        return await _call(app, lambda session, acting: retrieval_api.pick(
            session, acting, media_id, GrabIn(release_id=release_id, force=False)), change=True)

    @write("accept_follow_suggestion", "Get a suggested book from a follow, as `book`, `audiobook` or both.")
    async def accept_follow_suggestion(entry_id: int, formats: list[str] | None = None) -> dict[str, Any]:
        return await _call(app, lambda session, acting: follows_api.accept(session, acting, entry_id, formats),
                           change=True)

    @write("dismiss_follow_suggestion", "Dismiss a suggestion: that follow does not suggest it again.")
    async def dismiss_follow_suggestion(entry_id: int) -> dict[str, Any]:
        return await _call(app, lambda session, acting: follows_api.dismiss(session, acting, entry_id), change=True)

    @write("resolve_review_item", "Decide one item in review. `action` is confirm (give the `candidate` token from "
           "get_review_item), pick (give `media_id` of a book the library has), replace (for an item that matched "
           "a book the library holds: the held copy goes to the recycle area), enter (give `title` and `authors`) "
           "or leave (leave it unidentified; with `block_release` a download that was the wrong book is blocked). "
           "A stale item is refused and nothing changes. It cannot be bulk-confirmed.")
    async def resolve_review_item(item_id: int, action: str, candidate: str | None = None, media_id: int | None = None,
                                  title: str | None = None, authors: list[str] | None = None,
                                  block_release: bool = False) -> dict[str, Any]:
        def body(session: Session, acting: Acting):
            if action == "confirm":
                return review_api.confirm(session, acting, item_id, candidate or "")
            if action == "pick":
                return review_api.pick(session, acting, item_id, media_id or 0)
            if action == "replace":
                return review_api.replace(session, acting, item_id)
            if action == "enter":
                return review_api.enter(session, acting, item_id,
                                        ReviewEnterIn(title=title or "", authors=authors or []))
            if action == "leave":
                return review_api.leave(session, acting, item_id, ReviewLeaveIn(block_release=block_release))
            raise Refusal("review_candidate_invalid", {})
        return await _call(app, body, change=True)

    # --- resources ---------------------------------------------------------------------------------------------

    @server.resource("library://summary", name="library-summary", mime_type="application/json",
                     description="How many books and audiobooks the library has, how many are held and wanted.")
    async def summary() -> dict[str, Any]:
        def body(session: Session, acting: Acting):
            counts = browse.counts(session)
            return {"counts": {kind.value: total for kind, total in counts.items()},
                    "held": browse.held_count(session), "wanted": browse.wanted_count(session)}
        return await _call(app, body)

    @server.resource("library://health", name="library-health", mime_type="application/json",
                     description="The same list get_health gives.")
    async def health_resource() -> dict[str, Any]:
        return await _call(app, lambda session, acting: retrieval_api.connections_health(session))


def _origin(found) -> dict[str, Any]:
    def step(item) -> dict[str, Any]:
        out = asdict(item)
        out["recorded_at"] = item.recorded_at.isoformat()
        return out

    return {"media_id": found.media_id, "field": found.field, "current": step(found.current),
            "derived_from": [step(item) for item in found.derived_from]}


__all__ = ["LEFT_OUT", "READ_TOOLS", "RESOURCES", "WRITE_TOOLS", "register"]
