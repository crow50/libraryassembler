"""Want lists: paste or upload a list, follow its matching, confirm it and resolve what is left (slice 9, #218).

Any signed-in member may. Each route parses a form, calls a service and redirects with a message, or renders. Everything
works with no script; the list page polls one fragment (htmx, every 5 seconds, only while the tab is visible) to say how
far matching has got.
"""
from __future__ import annotations

from flask import Blueprint, make_response, render_template, request

from ..api.schemas import PageParams
from ..database import get_session
from ..library.kinds import MediaKind
from ..members import web
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash
from ..wantlists import parse, queue, service

bp = Blueprint("wantlists", __name__)
#: How many entries of one bucket a list page shows; the rest are a page away.
PAGE = 50


def _to(path: str, message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + path, message, category)


def _form(refusal: Refusal | None = None, **context):
    context.setdefault("error", refusal.detail if refusal else None)
    return make_response(render_template("wantlist_new.html", kinds=list(MediaKind), **context),
                         refusal.status if refusal else 200)


@bp.get("/wantlists")
def lists_page():
    """Every want list, newest first, with where it stands."""
    session = get_session()
    return render_template("wantlists.html", lists=[service.summary(session, one.id) for one in service.lists(session)])


@bp.get("/wantlists/new")
def new_page():
    """Make a list: paste lines, or choose a CSV (the next step maps its columns)."""
    return _form(values=request.args.to_dict())


@bp.post("/wantlists/new")
def new():
    """Make a list from pasted lines, or read an uploaded CSV and show the column mapping."""
    form, upload = request.form, request.files.get("file")
    try:
        if upload is not None and upload.filename:
            table = parse.read_csv(upload.read(parse.MAX_BYTES + 1))
            return render_template("wantlist_mapping.html", table=table, roles=parse.guess_mapping(table.headers),
                                   kind=form.get("kind", "book"), name=form.get("name", ""), all_roles=parse.ROLES,
                                   text=parse.to_csv(table))
        made = service.create_from_text(get_session(), web.acting(), form.get("kind", ""), form.get("text", ""),
                                        form.get("name"))
    except Refusal as refusal:
        return _form(refusal, values=form)
    return _to(f"/wantlists/{made.id}", f"Made “{made.name}”: the library is reading it.")


@bp.post("/wantlists/new/csv")
def new_from_csv():
    """Make a list from the CSV and the roles chosen for its columns."""
    form = request.form
    try:
        made = service.create_from_csv(get_session(), web.acting(), form.get("kind", ""), form.get("csv", ""),
                                       form.getlist("role"), form.get("name"))
    except Refusal as refusal:
        return _to("/wantlists/new", refusal.detail, REFUSAL)
    return _to(f"/wantlists/{made.id}", f"Made “{made.name}”: the library is reading it.")


@bp.get("/wantlists/<int:list_id>")
def list_page(list_id: int):
    """One list: the buckets with their counts, what each entry is and what can be done about it."""
    session, bucket = get_session(), request.args.get("bucket")
    try:
        found = service.summary(session, list_id)
    except Refusal as refusal:
        return _to("/wantlists", refusal.detail, REFUSAL)
    page = request.args.get("after")
    shown, cursor = service.entries(session, list_id, bucket=bucket, params=PageParams(limit=PAGE, cursor=page))
    return render_template("wantlist.html", summary=found, entries=shown, cursor=cursor, bucket=bucket,
                           titles=service.BUCKET_TITLES, order=service.BUCKET_ORDER, sentence=service.reason_sentence)


@bp.get("/wantlists/<int:list_id>/progress")
def progress(list_id: int):
    """How far matching has got, as a fragment the list page polls."""
    return render_template("_wantlist_progress.html", summary=service.summary(get_session(), list_id))


def _act(list_id: int, action, message: str, *args):
    try:
        result = action(get_session(), web.acting(), list_id, *args)
    except Refusal as refusal:
        return _to(f"/wantlists/{list_id}", refusal.detail, REFUSAL)
    return _to(f"/wantlists/{list_id}", message(result) if callable(message) else message)


@bp.post("/wantlists/<int:list_id>/confirm")
def confirm(list_id: int):
    """Confirm: the Matched entries are queued and the library wants them a few at a time."""
    said = "Confirmed: {} queued. The library wants them a few at a time, in list order."
    return _act(list_id, queue.confirm, lambda count: said.format(count))


@bp.post("/wantlists/<int:list_id>/discard")
def discard_list(list_id: int):
    return _act(list_id, queue.discard_list, "Discarded. What was already wanted stays wanted.")


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/choose")
def choose(list_id: int, entry_id: int):
    return _act(list_id, queue.choose, "That one is matched now. Confirm to want it.", entry_id,
                request.form.get("index", type=int, default=-1))


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/add-anyway")
def add_anyway(list_id: int, entry_id: int):
    return _act(list_id, queue.add_anyway, "Added and wanted. The library will check it against a metadata service "
                                           "when it can.", entry_id)


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/discard")
def discard(list_id: int, entry_id: int):
    return _act(list_id, queue.discard, "Left out.", entry_id)


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/rematch")
def rematch(list_id: int, entry_id: int):
    text = request.form.get("text", "")
    return _act(list_id, lambda session, acting, lid, eid: queue.rematch(session, acting, lid, eid, text=text),
                "Reading it again.", entry_id)


__all__ = ["bp"]
