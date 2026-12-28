"""The recycle area: taking a copy out of the library, and bringing it back (slice 7, #189, spec 4.10).

Each route parses the form, calls a service and redirects with a message.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..ingestion import recycle
from ..members import web
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("recycle", __name__)


@bp.get("/recycle")
def recycle_page():
    """What waits in the recycle area, with a Restore for each, and what needs a look."""
    session, acting = get_session(), web.acting()
    return render_template("recycle.html", waiting=recycle.waiting(session), gone=recycle.gone(session),
                           may_restore=lambda one: recycle.may_restore(acting, one),
                           note=lambda one: recycle.retention_note(session, one), sentence=recycle.sentence,
                           states=recycle.STATE_WORDS)


@bp.post("/copies/<int:copy_id>/remove")
def remove(copy_id: int):
    """Move a copy to the recycle area. "Get it again" is a box that is off unless it is ticked."""
    media_id = request.form.get("media_id", type=int)
    back = request.script_root + (f"/media/{media_id}" if media_id else "/recycle")
    try:
        done = recycle.remove_copy(get_session(), web.acting(), copy_id,
                                   get_it_again=bool(request.form.get("get_it_again")),
                                   block_release=bool(request.form.get("block_release")))
    except Refusal as refusal:
        return redirect_with_flash(back, refusal.detail, REFUSAL)
    return redirect_with_flash(back, recycle.removed_says(get_session(), done), CONFIRMATION)


@bp.post("/recycle/<int:recycled_id>/restore")
def restore(recycled_id: int):
    """Bring a recycled copy back: the same files in the same places."""
    try:
        done = recycle.restore(get_session(), web.acting(), recycled_id)
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/recycle", refusal.detail, REFUSAL)
    return redirect_with_flash(request.script_root + f"/media/{done.media_id}", recycle.restored_says(done),
                               CONFIRMATION)


__all__ = ["bp"]
