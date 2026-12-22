"""Sign-in and sign-out pages. Each parses the form, calls the service and answers."""
from __future__ import annotations

from flask import Blueprint, g, redirect, render_template, request

from ..database import get_session
from ..members import auth, sessions, setup, web
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("auth", __name__)


def _after_sign_in() -> str:
    return request.script_root + sessions.safe_next(request.values.get("next"))


@bp.get("/sign-in")
@sessions.public
def sign_in():
    """The sign-in form. Somebody already signed in goes on to where they were heading."""
    if g.member is not None:
        return redirect(_after_sign_in(), code=303)
    if setup.is_open(get_session()):
        return redirect(request.script_root + "/setup", code=303)  # nobody can sign in yet: there is no member
    return render_template("sign_in.html", next=sessions.safe_next(request.args.get("next")))


@bp.post("/sign-in")
@sessions.public
def sign_in_submit():
    """Check the name and password; on success start the session, else say so on the form again."""
    try:
        member = auth.sign_in(get_session(), request.form.get("name", ""), request.form.get("password", ""),
                              address=web.client_address())
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/sign-in", refusal.detail, REFUSAL)
    sessions.start(member, remember=request.form.get("remember") == "on")
    return redirect(_after_sign_in(), code=303)


@bp.post("/sign-out")
def sign_out():
    """End this browser's session."""
    sessions.end()
    return redirect_with_flash(request.script_root + "/sign-in", "You are signed out.", CONFIRMATION)


__all__ = ["bp"]
