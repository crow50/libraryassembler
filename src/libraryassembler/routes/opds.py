"""The OPDS 1.2 catalogue of ebooks (#268): feeds a reader app browses, and the files it downloads.

Every view here marks itself public, which only means the cookie sign-in does not apply: each one is signed in by
HTTP Basic, a member's name and one of their read-only API keys, and refuses everything else (``library/opds.py``).
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import wraps

from flask import Blueprint, Response, g, make_response, render_template, request, send_file

from ..database import get_session
from ..library import opds
from ..members import sessions, web
from ..refusal import Refusal

bp = Blueprint("opds", __name__, url_prefix="/opds")

KINDS = {"navigation": "application/atom+xml;profile=opds-catalog;kind=navigation",
         "acquisition": "application/atom+xml;profile=opds-catalog;kind=acquisition"}
_PICTURES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def _refused(refusal: Refusal) -> Response:
    """A plain answer with the reason's status; a sign-in problem also asks the app for its credentials again."""
    response = make_response(refusal.detail + "\n", refusal.status)
    response.headers["Content-Type"] = "text/plain; charset=utf-8"
    if refusal.status == 401:
        response.headers["WWW-Authenticate"] = 'Basic realm="LibraryAssembler", charset="UTF-8"'
    if refusal.code == "attempts_slowed":
        response.headers["Retry-After"] = str(refusal.details.get("retry_after", 1))
    return response


def catalogue(view):
    """Sign the request in with Basic before the view runs, and answer a refusal the way a reader app understands."""
    @wraps(view)
    def signed(*args, **kwargs):
        try:
            g.reader = opds.authenticate(get_session(), request.headers.get("Authorization"), web.client_address())
            return view(*args, **kwargs)
        except Refusal as refusal:
            return _refused(refusal)
    return sessions.public(signed)


def _feed(found: opds.Feed) -> Response:
    response = make_response(render_template("opds_feed.xml", feed=found, base=request.script_root,
                                             now=datetime.now(timezone.utc)))
    response.headers["Content-Type"] = KINDS[found.kind] + "; charset=utf-8"
    return response


def _page() -> int:
    return max(request.args.get("page", 1, type=int), 1)


@bp.get("/")
@catalogue
def start():
    """Where to go: recent, authors, series, titles, and the search."""
    return _feed(opds.root(get_session()))


@bp.get("/new")
@catalogue
def new():
    return _feed(opds.recent(get_session(), _page()))


@bp.get("/titles")
@catalogue
def titles():
    return _feed(opds.titles(get_session(), _page()))


@bp.get("/authors")
@catalogue
def authors():
    return _feed(opds.authors(get_session(), _page()))


@bp.get("/author")
@catalogue
def author():
    return _feed(opds.author_books(get_session(), request.args.get("name", ""), _page()))


@bp.get("/series")
@catalogue
def series_list():
    return _feed(opds.series_list(get_session(), _page()))


@bp.get("/series/<int:series_id>")
@catalogue
def series(series_id: int):
    return _feed(opds.series_books(get_session(), series_id, _page()))


@bp.get("/search")
@catalogue
def search():
    return _feed(opds.search(get_session(), request.args.get("q", ""), _page()))


@bp.get("/opensearch.xml")
@catalogue
def opensearch():
    """The search description a reader app reads to know where to send what a person types."""
    response = make_response(render_template("opds_opensearch.xml", base=request.script_root))
    response.headers["Content-Type"] = "application/opensearchdescription+xml; charset=utf-8"
    return response


@bp.get("/files/<int:copy_id>/<int:position>")
@catalogue
def file(copy_id: int, position: int):
    """One file of an ebook copy, and the read recorded: who, through which key, which copy."""
    path, name, mime = opds.download(get_session(), g.reader, copy_id, position)
    return send_file(path, mimetype=mime, as_attachment=True, download_name=name)


@bp.get("/cover/<int:media_id>")
@catalogue
def cover(media_id: int):
    path = opds.cover(get_session(), media_id)
    response = send_file(path, mimetype=_PICTURES.get(path.suffix, "image/jpeg"), max_age=3600)
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response
