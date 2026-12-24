"""The Settings pages: an index, and one page for each group of household settings. Admins only (spec section 5)."""
from __future__ import annotations

from flask import Blueprint, abort, current_app, render_template, request

from ..database import get_session
from ..members import web
from ..members.roles import Area, require
from ..refusal import Refusal
from .. import system
from ..settings import GROUPS, registry, service
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("settings", __name__)


@bp.before_request
def admins_only():
    """Everything here is for admins: anybody else is refused with the reason, whether they read or post."""
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)


@bp.get("/settings")
def index():
    """Where the settings are: one page for each group that has settings, and the Members page."""
    return render_template("settings.html", groups=registry.groups_with_settings())


@bp.get("/settings/system")
def system_page():
    """Settings > System: the configuration as it was read (read-only), the running version, the data directory's
    warnings, how to back up, and the settings of the System group."""
    return render_template("settings_system.html", info=system.describe(current_app.config["APP_CONFIG"]),
                           group=GROUPS["system"], views=service.group_views(get_session(), "system"))


@bp.get("/settings/<group>")
def group_page(group: str):
    """One group's settings, with a plain form."""
    if group not in GROUPS or not registry.in_group(group):
        abort(404)
    return render_template("settings_group.html", group=GROUPS[group], views=service.group_views(get_session(), group))


@bp.post("/settings/<group>")
def save_group(group: str):
    """Save what the page posted. A secret left blank is left alone; one that will not do changes nothing at all."""
    if group not in GROUPS or not registry.in_group(group):
        abort(404)
    where = f"{request.script_root}/settings/{group}"
    try:
        changed = service.apply_form(get_session(), web.acting(), group, request.form)
    except Refusal as refusal:
        return redirect_with_flash(where, refusal.detail, REFUSAL)
    message = "Saved." if changed else "Nothing was different, so nothing was changed."
    return redirect_with_flash(where, message, CONFIRMATION)


__all__ = ["bp"]
