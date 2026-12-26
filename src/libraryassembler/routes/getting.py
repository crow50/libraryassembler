"""Getting media: search now, choose a release by hand, block, cancel, and the Find page's "Get it" (slice 8, #204).

Any signed-in member may do all of this (only the connections are an admin's). Each route parses a form, calls the
service and redirects with a message, or renders. Everything works without a script; the Activity page's grab list is
the one place a poll (htmx, every 5 seconds, only while the tab is visible) refreshes a fragment.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..members import web
from ..refusal import Refusal
from ..retrieval import grabs, judge, wanted
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("getting", __name__)


def _to(path: str, message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + path, message, category)


@bp.post("/request")
def request_it():
    """"Get it": make the media a Find result names (or find the one it is) and mark it wanted."""
    form = request.form
    try:
        found, what = wanted.request_media(get_session(), web.acting(), kind=form.get("kind", ""),
                                           title=form.get("title", ""), authors=form.get("authors", ""),
                                           isbn=form.get("isbn"), asin=form.get("asin"))
    except Refusal as refusal:
        return _to("/find", refusal.detail, REFUSAL)
    said = {"made": "Added and wanted: the library will look for it.",
            "wanted": "Wanted: the library will look for it.",
            "already wanted": "It is already wanted.", "held": "It is already in the library."}[what]
    return _to(f"/media/{found.id}", f"“{found.title}”: {said}")


@bp.post("/media/<int:media_id>/search-now")
def search_now(media_id: int):
    """Start the search over: failures so far stop counting and the next round searches at once."""
    try:
        grabs.search_again(get_session(), web.acting(), media_id)
    except Refusal as refusal:
        return _to(f"/media/{media_id}", refusal.detail, REFUSAL)
    return _to("/wanted", "It will be searched again in the next half minute.")


@bp.get("/media/<int:media_id>/releases")
def releases(media_id: int):
    """Interactive search: every candidate the indexers offer, the verdict on each, and why one was rejected."""
    try:
        found = wanted.interactive(get_session(), web.acting(), media_id)
    except Refusal as refusal:
        return _to(f"/media/{media_id}", refusal.detail, REFUSAL)
    return render_template("releases.html", found=found, media=found.media)


@bp.post("/media/<int:media_id>/releases/grab")
def grab_release(media_id: int):
    """Grab the release chosen. A rejected one needs the forced box ticked: a person's choice overrides the rules."""
    try:
        wanted.pick(get_session(), web.acting(), media_id, request.form.get("release_id", type=int) or 0,
                    force=bool(request.form.get("force")))
    except Refusal as refusal:
        return _to(f"/media/{media_id}/releases", refusal.detail, REFUSAL)
    return _to(f"/media/{media_id}", "Handed to the download client. It is on the Activity page.")


@bp.post("/releases/<int:release_id>/block")
def block_release(release_id: int):
    """Put a release on the blocklist, with a note."""
    back = request.form.get("media_id", type=int)
    try:
        wanted.block_release(get_session(), web.acting(), release_id, request.form.get("note"))
    except Refusal as refusal:
        return _to(f"/media/{back}/releases" if back else "/blocklist", refusal.detail, REFUSAL)
    return _to(f"/media/{back}/releases" if back else "/blocklist", "Blocked. It will not be picked again.")


@bp.get("/blocklist")
def blocklist_page():
    """Every release that must not be picked, and who blocked it and why. A block can be removed by hand."""
    return render_template("blocklist.html", entries=judge.blocklist(get_session(), live_only=False),
                           sentence=lambda entry: judge.sentence_of(entry))


@bp.post("/blocklist/<int:entry_id>/remove")
def unblock(entry_id: int):
    try:
        judge.unblock(get_session(), web.acting(), entry_id)
    except Refusal as refusal:
        return _to("/blocklist", refusal.detail, REFUSAL)
    return _to("/blocklist", "Removed from the blocklist. A release you choose by hand is never refused for it.")


@bp.post("/grabs/<int:grab_id>/cancel")
def cancel(grab_id: int):
    """Stop a grab: the job leaves the client, nothing is blocklisted, nothing counts against the media."""
    back = request.form.get("back") or "/wanted"
    try:
        grabs.cancel(get_session(), web.acting(), grab_id)
    except Refusal as refusal:
        return _to(back, refusal.detail, REFUSAL)
    return _to(back, "Cancelled. The download was removed from the client and nothing was blocklisted.")


@bp.get("/activity/grabs")
def grabs_fragment():
    """The grabs in flight, as a fragment the Activity page polls."""
    return render_template("_grabs.html", grabs=wanted.in_flight(get_session()), held_why=wanted.held_sentence)


__all__ = ["bp"]
