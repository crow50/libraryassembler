"""The account page every member has: change their own password, sign out everywhere, and (from #91) their keys."""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..members import service, sessions, web
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("account", __name__)


@bp.get("/account")
def account():
    """The signed-in member's own page. Nothing on it is for admins only."""
    return render_template("account.html")


@bp.post("/account/password")
def change_password():
    """Change the member's own password, which needs the current one. Other browsers are signed out."""
    form = request.form
    try:
        member = service.change_password(get_session(), web.acting(), form.get("current_password", ""),
                                         form.get("new_password", ""), address=web.client_address())
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/account", refusal.detail, REFUSAL)
    web.keep_signed_in(member)
    return redirect_with_flash(request.script_root + "/account", "Your password is changed. Every other browser "
                               "you were signed in on is signed out.", CONFIRMATION)


@bp.post("/account/sign-out-everywhere")
def sign_out_everywhere():
    """End every session of this member, this browser's too."""
    service.sign_out_everywhere(get_session(), web.acting())
    sessions.end()
    return redirect_with_flash(request.script_root + "/sign-in", "You are signed out everywhere.", CONFIRMATION)


__all__ = ["bp"]
