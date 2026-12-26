"""Uploading files, and the Activity page (slice 6, #144, #148, spec section 5).

Each route parses the form, calls a service and redirects with a message, or renders. A refusal at the door draws the
upload page again with the reason.
"""
from __future__ import annotations

from flask import Blueprint, g, make_response, render_template, request

from ..database import get_session
from ..ingestion import identify, leftovers, organize, service, undo
from ..library import overview
from ..library.kinds import MediaKind
from ..members import web
from ..members.roles import Area, require
from ..refusal import Refusal
from ..retrieval import wanted
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("ingest", __name__)


def _page(refusal: Refusal | None = None, kind: str = "book"):
    context = overview.overview(get_session(), g.member)
    return make_response(render_template("upload.html", error=refusal.detail if refusal else None, kind=kind,
                                         kinds=context["kinds"]), refusal.status if refusal else 200)


@bp.get("/upload")
def upload_page():
    """Choose a kind, then the files. The drop folder is for anything larger than the upload limit."""
    return _page(kind=request.args.get("kind", "book"))


@bp.post("/upload")
def upload():
    """Receive files of one kind into that kind's working folder and split them into items."""
    uploads = [(file.filename or "", file.stream) for file in request.files.getlist("files") if file.filename]
    try:
        arrival = service.receive_upload(get_session(), web.acting(), request.form.get("kind", ""), uploads)
        decided = identify.identify_arrival(get_session(), web.acting(), arrival)
        organize.organize_arrival(get_session(), web.acting(), arrival)
    except Refusal as refusal:
        return _page(refusal, request.form.get("kind", "book"))
    return redirect_with_flash(request.script_root + "/activity", identify.summary(len(uploads), arrival, decided),
                               CONFIRMATION)


@bp.get("/activity")
def activity():
    """What is arriving and what needs a look: items in review or failed first, then recent arrivals."""
    arrivals, _ = service.recent(get_session())
    acting, session = web.acting(), get_session()
    return render_template("activity.html", waiting=service.waiting(session), arrivals=arrivals,
                           leftover_files=leftovers.waiting(session), admin=acting.role.value == "admin",
                           goes_at=lambda one: leftovers.goes_at(session, one),
                           sentence=service.reason_sentence, complete=service.is_complete, kinds=list(MediaKind),
                           grabs=wanted.in_flight(session), held_why=wanted.held_sentence,
                           may_undo=lambda arrival: undo.may_undo_arrival(get_session(), acting, arrival))


@bp.post("/leftovers/purge")
def purge_leftovers():
    """Delete every leftover now, without waiting for the retention period. Admins only."""
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)
    deleted = leftovers.purge(get_session(), everything=True)
    return redirect_with_flash(request.script_root + "/activity",
                               f"Deleted {deleted} leftover file{'' if deleted == 1 else 's'}.", CONFIRMATION)


@bp.post("/arrivals/<int:arrival_id>/undo")
def undo_arrival(arrival_id: int):
    """Take back everything an arrival placed. The files go back where they arrived."""
    try:
        items = undo.undo_arrival(get_session(), web.acting(), arrival_id)
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/activity", refusal.detail, REFUSAL)
    return redirect_with_flash(request.script_root + "/activity",
                               f"Took back {len(items)} cop{'y' if len(items) == 1 else 'ies'}. "
                               "The files are where they arrived.", CONFIRMATION)


@bp.post("/copies/<int:copy_id>/undo")
def undo_copy(copy_id: int):
    """Take one placed copy back out of the library."""
    try:
        item = undo.undo_copy(get_session(), web.acting(), copy_id)
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/activity", refusal.detail, REFUSAL)
    return redirect_with_flash(request.script_root + f"/media/{item.media_id}",
                               f"Took “{item.label}” back out of the library. The files are where they arrived.",
                               CONFIRMATION)


__all__ = ["bp"]
