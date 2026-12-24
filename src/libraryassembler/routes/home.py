"""The home page is the library: the setup status, and the media of one kind, sorted and searched (spec section 5)."""
from __future__ import annotations

from flask import Blueprint, g, render_template, request

from ..database import get_session
from ..library import browse, overview

bp = Blueprint("home", __name__)


@bp.get("/")
def index():
    """The library's front page: the Books and Audiobooks tabs, a search, and the media of the tab."""
    listing = browse.browse(get_session(), request.args.get("kind"), sort=request.args.get("sort", "title"),
                            query=request.args.get("q", ""), page=request.args.get("page"))
    return render_template("index.html", listing=listing, counts=browse.counts(get_session()),
                           sorts=list(browse.Sort), **overview.overview(get_session(), g.member))
