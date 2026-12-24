"""Uploading files, and the Activity page (slice 6, #144, #148, spec section 5).

Each route parses the form, calls a service and redirects with a message, or renders. A refusal at the door draws the
upload page again with the reason.
"""
from __future__ import annotations

from flask import Blueprint, g, make_response, render_template, request

from ..database import get_session
from ..ingestion import identify, organize, service
from ..library import overview
from ..library.kinds import MediaKind
from ..members import web
from ..refusal import Refusal
from ..ui import CONFIRMATION, redirect_with_flash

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
    return render_template("activity.html", waiting=service.waiting(get_session()), arrivals=arrivals,
                           sentence=service.reason_sentence, complete=service.is_complete, kinds=list(MediaKind))


__all__ = ["bp"]
