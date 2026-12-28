"""The Review page (slice 6, #262, spec section 5): a rail of the items waiting, and one item with its evidence.

Each route parses a form, calls the review service and redirects to the next open item with a message and an undo line.
A refusal (an item someone else already decided, Back after a decision) says so and changes nothing.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..ingestion import review
from ..members import web
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("review", __name__)


def _reason() -> str | None:
    return request.args.get("reason") or request.form.get("reason") or None


def _to(item_id: int | None, message: str, category: str = CONFIRMATION, decided: int | None = None):
    query = []
    if _reason():
        query.append(f"reason={_reason()}")
    if decided:
        query.append(f"decided={decided}")
    base = f"/review/{item_id}" if item_id else "/review"
    return redirect_with_flash(request.script_root + base + ("?" + "&".join(query) if query else ""), message,
                               category)


def _next(item_id: int):
    found = review.next_open(get_session(), item_id, _reason())
    return found.id if found is not None and found.id != item_id else None


@bp.get("/review")
def index():
    """The first item waiting; an empty page when there is none."""
    first = review.next_open(get_session(), 0, _reason())
    if first is not None:
        suffix = f"?reason={_reason()}" if _reason() else ""
        return _plain_redirect(f"/review/{first.id}{suffix}")
    decided = request.args.get("decided", type=int)
    return render_template("review.html", page=None, rail=review.waiting(get_session(), reason=_reason()),
                           reason=_reason(), q="", lib="", decided=decided,
                           undoable=review.can_undo(get_session(), decided))


def _plain_redirect(path: str):
    from flask import redirect

    return redirect(request.script_root + path, code=303)


@bp.get("/review/<int:item_id>")
def page(item_id: int):
    q, lib = request.args.get("q", ""), request.args.get("lib", "")
    try:
        found = review.page(get_session(), web.acting(), item_id, reason=_reason(), text=q or None, lib=lib,
                            decided=request.args.get("decided", type=int))
    except Refusal as refusal:
        return _to(None, refusal.detail, REFUSAL)
    return render_template("review.html", page=found, reason=_reason(), q=q, lib=lib, decided=found.decided,
                           undoable=found.undoable)


def _decide(item_id: int, action, said: str):
    try:
        action()
    except Refusal as refusal:
        return _to(item_id if refusal.code != "review_item_not_found" else None, refusal.detail, REFUSAL)
    return _to(_next(item_id), said, CONFIRMATION, decided=item_id)


@bp.post("/review/<int:item_id>/confirm")
def confirm(item_id: int):
    """Confirm one candidate. Nothing is chosen for you and nothing is confirmed in bulk."""
    return _decide(item_id, lambda: review.confirm(get_session(), web.acting(), item_id, request.form.get("token", "")),
                   "Confirmed. It is being filed.")


@bp.post("/review/<int:item_id>/pick")
def pick(item_id: int):
    return _decide(item_id, lambda: review.pick(get_session(), web.acting(), item_id,
                                                request.form.get("media_id", type=int) or 0),
                   "Filed under the book you picked.")


@bp.post("/review/<int:item_id>/replace")
def replace(item_id: int):
    """Replace the copy the library holds with this one; the held copy goes to the recycle area once this is filed."""
    return _decide(item_id, lambda: review.replace(get_session(), web.acting(), item_id),
                   "Filed. The copy that was held goes to the recycle area, where it can be restored.")


@bp.post("/review/<int:item_id>/enter")
def enter(item_id: int):
    return _decide(item_id, lambda: review.enter(get_session(), web.acting(), item_id, request.form.get("title", ""),
                                                 request.form.get("authors", "")),
                   "Filed as the book you entered.")


@bp.post("/review/<int:item_id>/leave")
def leave(item_id: int):
    block = request.form.get("block_release") is not None
    return _decide(item_id, lambda: review.leave(get_session(), web.acting(), item_id, block_release=block),
                   "Left unidentified. It stays where it arrived." + (" Its release is blocked and the next one is "
                                                                      "being searched for." if block else ""))


@bp.post("/review/<int:item_id>/undo")
def undo(item_id: int):
    try:
        item = review.undo_decision(get_session(), web.acting(), item_id)
    except Refusal as refusal:
        return _to(item_id, refusal.detail, REFUSAL)
    return _to(item.id, "Taken back. It is waiting for a decision again.")


__all__ = ["bp"]
