"""The home page is the library: the setup status, and the media of one kind, sorted and searched (spec section 5)."""
from __future__ import annotations

from flask import Blueprint, g, render_template, request

from ..database import get_session
from ..library import browse, overview
from ..retrieval import wanted as retrieval_wanted

bp = Blueprint("home", __name__)


@bp.get("/")
def index():
    """The library's front page: the Books and Audiobooks tabs, a search, and the media of the tab."""
    session = get_session()
    listing = browse.browse(session, request.args.get("kind"), sort=request.args.get("sort", "title"),
                            query=request.args.get("q", ""), page=request.args.get("page"))
    return render_template("index.html", listing=listing, counts=browse.counts(session),
                           states=retrieval_wanted.states_for(session, [row.id for row in listing.rows]),
                           sorts=list(browse.Sort), **overview.overview(session, g.member))
