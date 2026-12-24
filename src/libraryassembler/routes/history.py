"""The admin History page: everything that happened, filtered (slice 5, #158, spec 4.3 and section 5). Admins only."""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..api.schemas import PageParams
from ..database import get_session
from ..members import web
from ..members.roles import Area, require
from ..provenance.history import log, members_seen, parse_filters
from ..provenance.vocabulary import ActivityKind
from ..refusal import Refusal
from ..ui import REFUSAL, redirect_with_flash

bp = Blueprint("history", __name__)


@bp.before_request
def admins_only():
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)


@bp.get("/history")
def history_page():
    """Newest first, a page at a time. The filters are in the address, so a view can be bookmarked."""
    try:
        filters = parse_filters(request.args)
    except Refusal as refusal:
        return redirect_with_flash(request.script_root + "/history", refusal.detail, REFUSAL)
    page = log(get_session(), filters, PageParams(limit=50, cursor=request.args.get("cursor") or None))
    return render_template("history.html", page=page, filters=filters, members=members_seen(get_session()),
                           kinds=[kind.value for kind in ActivityKind])


__all__ = ["bp"]
