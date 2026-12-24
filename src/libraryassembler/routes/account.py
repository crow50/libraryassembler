"""The account page every member has: change their own password, sign out everywhere, and (from #91) their keys."""
from __future__ import annotations

from flask import Blueprint, g, make_response, render_template, request

from ..api import switch
from ..database import get_session
from ..members import keys, service, sessions, web
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("account", __name__)


def _back(message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + "/account#api-keys", message, category)


@bp.get("/account")
def account():
    """The signed-in member's own page. Nothing on it is for admins only. It may show a new key: never cached."""
    page = render_template("account.html", keys=keys.keys_of(get_session(), g.member.id), new_key=web.take_new_key(),
                           expiries=list(keys.EXPIRIES), scopes=list(keys.Scope),
                           api_on=switch.enabled(get_session()))
    response = make_response(page)
    response.headers["Cache-Control"] = "no-store"
    return response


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


@bp.post("/account/keys")
def create_key():
    """Make an API key for this member. It is shown once, on the page this redirects to."""
    form = request.form
    try:
        info, key = keys.create_key(get_session(), web.acting(), label=form.get("label", ""),
                                    scope=form.get("scope") or keys.DEFAULT_SCOPE.value,
                                    expiry=form.get("expiry") or keys.DEFAULT_EXPIRY)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    web.hold_new_key(key)
    return _back(f"The key “{info.label}” is made. Copy it now: it is shown once and cannot be shown again.")


@bp.post("/account/keys/<int:pk>/revoke")
def revoke_key(pk: int):
    """Revoke one of this member's keys. Anything that uses it is refused from now on."""
    info = keys.revoke_key(get_session(), web.acting(), pk)
    return _back(f"The key “{info.label}” is revoked.")


@bp.post("/account/sign-out-everywhere")
def sign_out_everywhere():
    """End every session of this member, this browser's too."""
    service.sign_out_everywhere(get_session(), web.acting())
    sessions.end()
    return redirect_with_flash(request.script_root + "/sign-in", "You are signed out everywhere.", CONFIRMATION)


__all__ = ["bp"]
