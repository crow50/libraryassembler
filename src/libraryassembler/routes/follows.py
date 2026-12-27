"""The Follows page, and the buttons that make, change and answer a follow (slice 10, #245, spec 4.11 and 5).

Each route parses a form, calls the follows service and redirects with a message, or renders. Any member may follow,
change a follow and answer a suggestion. Everything works without a script.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..follows import service as follows
from ..follows.models import EntryState, State
from ..members import web
from ..metadata.providers import ProviderUnavailable
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("follows", __name__)
NOUN = {"book": "ebooks", "audiobook": "audiobooks"}


def _to(path: str, message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + path, message, category)


def _safe(back: str, default: str = "/follows") -> str:
    ok = back.startswith(("/follows", "/add", "/series/", "/authors")) and "//" not in back and "\\" not in back
    return back if ok else default


def _formats(text: str | None) -> list[str] | None:
    parts = [part for part in (text or "").split(",") if part]
    return parts or None


@bp.get("/follows")
def follows_page():
    """Every follow with what it last found, and the suggestions waiting for an answer."""
    session = get_session()
    tab = "suggestions" if request.args.get("tab") == "suggestions" else "follows"
    return render_template("follows.html", tab=tab, follows=follows.listing(session),
                           suggestions=follows.suggestions(session), noun=NOUN)


@bp.get("/follows/<int:follow_id>")
def follow_page(follow_id: int):
    """One follow: its entries by state, and the backfill it can offer."""
    session = get_session()
    try:
        found = follows.get(session, follow_id)
    except Refusal as refusal:
        return _to("/follows", refusal.detail, REFUSAL)
    by_state = {state: follows.entries(found, state.value) for state in EntryState}
    plan = follows.backfill_plan(session, follow_id) if found.state != State.ENDED.value else []
    return render_template("follow.html", follow=found, by_state=by_state, plan=plan, noun=NOUN,
                           open_back=sum(len(part.to_get) for part in plan))


@bp.post("/follows/series")
def follow_series():
    """Follow a series from a result or the series page."""
    form = request.form
    back = _safe(form.get("back", ""))
    try:
        made = follows.follow_series(get_session(), web.acting(), form.get("series_key", ""),
                                     formats=_formats(form.get("formats")), mode=form.get("mode") or None)
    except Refusal as refusal:
        return _to(back, refusal.detail, REFUSAL)
    except ProviderUnavailable as outage:
        return _to(back, str(outage), REFUSAL)
    return _to(f"/follows/{made.id}", f"Following “{made.name}”: the library will want new entries as they appear.")


@bp.get("/follows/author")
def author_pick():
    """Pick the author a follow means among the authors the provider knows by this name."""
    name = request.args.get("name", "").strip()
    try:
        found = follows.candidates(get_session(), name) if name else []
    except Refusal as refusal:
        return _to(_safe(request.args.get("back", ""), "/authors?name=" + name), refusal.detail, REFUSAL)
    except ProviderUnavailable as outage:
        return render_template("follow_author.html", name=name, candidates=[], error=str(outage))
    return render_template("follow_author.html", name=name, candidates=found, error=None)


@bp.post("/follows/author")
def follow_author():
    form = request.form
    try:
        made = follows.follow_author(get_session(), web.acting(), form.get("author_key", ""), form.get("name", ""),
                                     formats=_formats(form.get("formats")), mode=form.get("mode") or None)
    except Refusal as refusal:
        return _to("/follows", refusal.detail, REFUSAL)
    except ProviderUnavailable as outage:
        return _to("/follows", str(outage), REFUSAL)
    return _to(f"/follows/{made.id}", f"Following {made.name}: new works are offered as suggestions.")


@bp.post("/follows/<int:follow_id>/sync")
def sync(follow_id: int):
    """Check now."""
    try:
        done = follows.sync(get_session(), web.acting(), follow_id)
    except Refusal as refusal:
        return _to("/follows", refusal.detail, REFUSAL)
    return _to(_safe(request.form.get("back", ""), f"/follows/{follow_id}"), done.say,
               CONFIRMATION if done.ok else REFUSAL)


@bp.post("/follows/<int:follow_id>/update")
def update(follow_id: int):
    form = request.form
    try:
        follows.update(get_session(), web.acting(), follow_id, mode=form.get("mode") or None,
                       formats=_formats(form.get("formats")))
    except Refusal as refusal:
        return _to(f"/follows/{follow_id}", refusal.detail, REFUSAL)
    return _to(f"/follows/{follow_id}", "Saved.")


@bp.post("/follows/<int:follow_id>/pause")
def pause(follow_id: int):
    on = request.form.get("on", "1") == "1"
    try:
        follows.pause(get_session(), web.acting(), follow_id, on)
    except Refusal as refusal:
        return _to("/follows", refusal.detail, REFUSAL)
    return _to("/follows", "Paused: nothing is checked or wanted until it is resumed." if on else "Resumed.")


@bp.post("/follows/<int:follow_id>/unfollow")
def unfollow(follow_id: int):
    try:
        done = follows.unfollow(get_session(), web.acting(), follow_id)
    except Refusal as refusal:
        return _to("/follows", refusal.detail, REFUSAL)
    return _to("/follows", f"No longer following “{done.name}”. What it wanted stays wanted.")


@bp.post("/follows/<int:follow_id>/backfill")
def backfill(follow_id: int):
    """Want the back catalogue: the one confirmation after the preview on the follow's page."""
    try:
        made = follows.backfill(get_session(), web.acting(), follow_id)
    except Refusal as refusal:
        return _to(f"/follows/{follow_id}", refusal.detail, REFUSAL)
    said = "; ".join(f"{count} {NOUN[kind]}" for kind, count, _ in made if count)
    return _to(f"/follows/{follow_id}", f"Getting the back catalogue: {said}. The library wants five at a time, in "
                                        "reading order.")


@bp.post("/follows/entries/<int:entry_id>/accept")
def accept(entry_id: int):
    form = request.form
    back = _safe(form.get("back", ""), "/follows?tab=suggestions")
    try:
        got = follows.accept(get_session(), web.acting(), entry_id, _formats(form.get("formats")))
    except Refusal as refusal:
        return _to(back, refusal.detail, REFUSAL)
    return _to(back, "; ".join(f"{NOUN[one.kind]} {one.said}" for one in got).capitalize() + ".")


@bp.post("/follows/entries/<int:entry_id>/dismiss")
def dismiss(entry_id: int):
    back = _safe(request.form.get("back", ""), "/follows?tab=suggestions")
    try:
        done = follows.dismiss(get_session(), web.acting(), entry_id)
    except Refusal as refusal:
        return _to(back, refusal.detail, REFUSAL)
    return _to(back, f"Dismissed “{done.title}”. It will not be suggested again by this follow.")


__all__ = ["bp"]
