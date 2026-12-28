"""The bulk preview pages (slice 11, #265, spec 4.12): a job's progress, its preview, and the moves it made.

Admins only, as every household setting is. Each route parses a form, calls the bulk service and redirects with a
message. Nothing moves until the preview is confirmed.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..library import bulk
from ..members import web
from ..members.roles import Area, require
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("bulk", __name__)


@bp.before_request
def admins_only():
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)


def _to(path: str, message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + path, message, category)


@bp.get("/bulk")
def jobs():
    return render_template("bulk_list.html", jobs=bulk.jobs(get_session()))


@bp.get("/bulk/<int:job_id>")
def job(job_id: int):
    session = get_session()
    try:
        found = bulk.get(session, job_id)
    except Refusal as refusal:
        return _to("/bulk", refusal.detail, REFUSAL)
    after, group = request.args.get("after", 0, type=int), request.args.get("group")
    status = request.args.get("status") or ("planned" if found.state in ("ready", "planning") else None)
    rows = bulk.rows_page(session, job_id, status=status, group=group, after=after)
    return render_template("bulk.html", job=found, rows=rows, groups=bulk.groups(session, job_id),
                           warnings=bulk.warnings(session, job_id), status=status, group=group,
                           next_after=rows[-1].id if len(rows) == bulk.PAGE_SIZE else None)


@bp.post("/bulk/rename")
def rename():
    """Rename and organize: every held copy, or those of one book, a series or an author, through the preview."""
    session = get_session()
    try:
        started = bulk.start_for(session, web.acting(), media_id=request.form.get("media_id", type=int),
                                 series_id=request.form.get("series_id", type=int),
                                 author=request.form.get("author") or None)
    except Refusal as refusal:
        return _to(request.form.get("back") or "/bulk", refusal.detail, REFUSAL)
    return _to(f"/bulk/{started.id}", "The preview is being built. Nothing moves until you confirm it.")


@bp.post("/bulk/<int:job_id>/confirm")
def confirm(job_id: int):
    try:
        bulk.confirm(get_session(), web.acting(), job_id, request.form.getlist("leave_out"))
    except Refusal as refusal:
        return _to(f"/bulk/{job_id}", refusal.detail, REFUSAL)
    return _to(f"/bulk/{job_id}", "Confirmed. The copies are being moved, a few at a time.")


@bp.post("/bulk/<int:job_id>/cancel")
def cancel(job_id: int):
    try:
        bulk.cancel(get_session(), web.acting(), job_id)
    except Refusal as refusal:
        return _to(f"/bulk/{job_id}", refusal.detail, REFUSAL)
    return _to("/bulk", "The preview was thrown away. Nothing was moved.")


@bp.post("/bulk/<int:job_id>/undo")
def undo(job_id: int):
    try:
        bulk.request_undo(get_session(), web.acting(), job_id)
    except Refusal as refusal:
        return _to(f"/bulk/{job_id}", refusal.detail, REFUSAL)
    return _to(f"/bulk/{job_id}", "Taking the whole batch back, a few copies at a time.")


__all__ = ["bp"]
