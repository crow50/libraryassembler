"""The home page: whether each kind is set up and, for an admin, the setup checklist."""
from __future__ import annotations

from flask import Blueprint, g, render_template

from ..database import get_session
from ..library import overview

bp = Blueprint("home", __name__)


@bp.get("/")
def index():
    """The library's front page. Until the library pages exist (slice 5) it says whether each kind is set up."""
    return render_template("index.html", **overview.overview(get_session(), g.member))
