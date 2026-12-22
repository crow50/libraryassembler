"""The first-run setup page: it exists only while the library has no admin."""
from __future__ import annotations

from flask import Blueprint, abort, current_app, render_template, request

from ..database import get_session
from ..members import sessions, setup
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("setup", __name__)


@bp.get("/setup")
@sessions.public
def setup_form():
    """The form that makes the first admin. Not there once an admin exists."""
    if not setup.is_open(get_session()):
        abort(404)
    return render_template("setup.html")


@bp.post("/setup")
@sessions.public
def setup_submit():
    """Make the first admin with a valid setup code, sign them in and take them home."""
    if not setup.is_open(get_session()):
        abort(404)
    try:
        member = setup.create_first_admin(current_app, get_session(), code=request.form.get("code", ""),
                                          name=request.form.get("name", ""),
                                          password=request.form.get("password", ""))
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/setup", refusal.detail, REFUSAL)
    sessions.start(member, remember=False)
    return redirect_with_flash(request.script_root + "/", f"Welcome, {member.name}. You are the admin of this "
                               "library.", CONFIRMATION)


__all__ = ["bp"]
