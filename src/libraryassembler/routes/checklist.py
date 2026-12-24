"""The setup checklist page, and dismissing and bringing back its optional items. Admins only."""
from __future__ import annotations

from flask import Blueprint, abort, render_template, request

from ..database import get_session
from ..library import checklist
from ..members import web
from ..members.roles import Area, require
from ..ui import CONFIRMATION, redirect_with_flash

bp = Blueprint("checklist", __name__)


@bp.before_request
def admins_only():
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)


@bp.get("/checklist")
def page():
    """Every item of the checklist, dismissed ones too, whether or not it still shows on the home page."""
    entries = checklist.items(get_session())
    return render_template("checklist.html", entries=entries, complete=checklist.required_done(entries),
                           any_dismissed=any(entry.dismissed for entry in entries))


@bp.post("/checklist/dismiss/<key>")
def dismiss(key: str):
    """Dismiss an optional item that is not done. A needed item, or one that is done, cannot be."""
    try:
        checklist.dismiss(get_session(), web.acting(), key)
    except KeyError:
        abort(404)
    return redirect_with_flash(request.script_root + "/", "Dismissed. Settings, Setup checklist brings it back.",
                               CONFIRMATION)


@bp.post("/checklist/reopen")
def reopen():
    """Bring every dismissed item back."""
    checklist.reopen(get_session(), web.acting())
    return redirect_with_flash(request.script_root + "/checklist", "The dismissed items are back.", CONFIRMATION)


__all__ = ["bp"]
