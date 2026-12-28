"""The pages of one media, adding and editing it, and the wanted list (slice 5, #137, spec section 5).

Each route parses a form, calls a service and redirects with a message, or renders. A refusal is said in the sentence
of its reason: on a form that has values to keep, the form is drawn again with them; otherwise it is flashed.
"""
from __future__ import annotations

from urllib.parse import urlencode

from flask import Blueprint, make_response, redirect, render_template, request, send_file

from ..api.schemas import PageParams
from ..database import get_session
from ..ingestion import recycle, undo
from ..finding import getting, wholeseries
from ..follows import service as follows
from ..finding import search as finding
from ..library import authors, browse, covers, delete, detail, fields, files, media, merge, series
from ..library.kinds import MediaKind
from ..members import web
from ..retrieval import wanted as retrieval_wanted
from ..metadata import service as metadata
from ..metadata.providers import ProviderUnavailable
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("library", __name__)


def _to(path: str, message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + path, message, category)


def _refused(refusal: Refusal, path: str):
    return _to(path, refusal.detail, REFUSAL)


def _form_page(template: str, refusal: Refusal | None = None, **context):
    """Draw a form again with what was typed and the reason it was refused, with that reason's status.

    A page that says something else went wrong (a service that did not answer) passes its own ``error``.
    """
    context.setdefault("error", refusal.detail if refusal else None)
    return make_response(render_template(template, **context), refusal.status if refusal else 200)


@bp.get("/wanted")
def wanted_page():
    """What the household wants. Finding and fetching it is a later slice; until then this is the list."""
    session = get_session()
    listing = browse.browse(session, None, sort=request.args.get("sort", "title"),
                            query=request.args.get("q", ""), page=request.args.get("page"), wanted_only=True,
                            all_kinds=True)
    return render_template("wanted.html", listing=listing, sorts=list(browse.Sort),
                           states=retrieval_wanted.states_for(session, [row.id for row in listing.rows]))


_PICTURES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


@bp.get("/media/<int:media_id>/cover")
def cover(media_id: int):
    """The cover picture of a media, from the copy kept here. 404 when there is none: the page draws a blank cover."""
    path = covers.cover_path(get_session(), media_id)
    if path is None:
        return make_response("", 404)
    response = send_file(path, mimetype=_PICTURES.get(path.suffix, "image/jpeg"), max_age=7 * 24 * 3600)
    response.headers["Cache-Control"] = "private, max-age=604800"
    return response


@bp.post("/media/<int:media_id>/cover/choose")
def choose_cover(media_id: int):
    """Choose the cover from the file itself or from Open Library. It is a revision, so it can be taken back."""
    try:
        covers.choose(get_session(), web.acting(), media_id, request.form.get("source", ""))
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{media_id}", "The cover is changed. The one before is in History and can be taken back.")


@bp.post("/media/<int:media_id>/cover/upload")
def upload_cover(media_id: int):
    """Use a picture of your own as the cover. It must be a JPEG, PNG or WebP picture, 5 MB at most."""
    sent = request.files.get("picture")
    data = sent.stream.read(covers.MAX_UPLOAD + 1) if sent is not None and sent.filename else b""
    try:
        covers.upload(get_session(), web.acting(), media_id, data)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{media_id}", "Your picture is the cover now. The one before is in History and can be "
                                     "taken back.")


@bp.get("/series")
def series_list():
    """Every series, with how many media it has."""
    page = series.list_series(get_session(), PageParams(limit=200))
    return render_template("series_list.html", series_list=page.items)


@bp.get("/series/<int:series_id>")
def series_page(series_id: int):
    """One series: its entries in reading order, each linked, with whether a copy is held."""
    found = series.get(get_session(), series_id)
    nouns = [wholeseries.NAMES[kind] for kind in wholeseries.wanted_kinds(get_session(), found.id)]
    return render_template("series.html", series=found, entries=series.entries(found), wanted_kinds=nouns)


@bp.get("/authors")
def author_page():
    """Everything the library has by one author."""
    return render_template("author.html", page=authors.works_of(get_session(), request.args.get("name", "")))


@bp.get("/add")
def add_page():
    """The Add page: one search box. With ``q`` it shows the works that match, grouped by series, and what the library
    has of each as an ebook and as an audiobook (#231)."""
    query = request.args.get("q", "").strip()
    if not query:
        return render_template("add.html", error=None, q="", found=None)
    try:
        found = finding.search(get_session(), web.acting(), query, refresh=bool(request.args.get("refresh")))
    except Refusal as refusal:
        return _form_page("add.html", refusal, q=query, found=None)
    except ProviderUnavailable as outage:
        return _form_page("add.html", None, error=str(outage), q=query, found=None)
    return render_template("add.html", error=None, q=query, found=found)


def _safe_back(back: str, default: str = "/add") -> str:
    """Where a form sends the person back to: a page of this application, never another host."""
    ok = back.startswith(("/add", "/series/", "/media/", "/wanted")) and "//" not in back and "\\" not in back
    return back if ok else default


def _formats(text: str) -> list[str]:
    return [part for part in text.split(",") if part]


@bp.get("/add/series/<series_key>")
def add_series_page(series_key: str):
    """What getting every book of a series would do, and the one button that does it (#232)."""
    formats = _formats(request.args.get("formats", ""))
    back = _safe_back(request.args.get("back", ""))
    try:
        found = wholeseries.plan(get_session(), web.acting(), series_key, formats)
    except Refusal as refusal:
        return _refused(refusal, back)
    except ProviderUnavailable as outage:
        return _to(back, str(outage), REFUSAL)
    return render_template("add_series.html", plan=found, formats=",".join(formats), back=back,
                           series_key=series_key.upper())


@bp.post("/add/series/<series_key>/get")
def add_series_get(series_key: str):
    """Want every book of the series not yet held or wanted, in the formats chosen (#232), and follow it as well when
    the box is ticked."""
    back = _safe_back(request.form.get("back", ""))
    follow = request.form.get("follow") is not None
    try:
        done = follows.get_and_follow(get_session(), web.acting(), series_key,
                                      _formats(request.form.get("formats", "")), follow=follow)
    except Refusal as refusal:
        return _refused(refusal, back)
    except ProviderUnavailable as outage:
        return _to(back, str(outage), REFUSAL)
    return _to(back, done.say())


@bp.post("/add/series/<series_key>/follow")
def add_series_follow(series_key: str):
    """Follow a series with nothing left to get, from the Get all page."""
    back = _safe_back(request.form.get("back", ""))
    done = follows.follow_only(get_session(), web.acting(), series_key, _formats(request.form.get("formats", "")))
    return _to(back, done.say(), REFUSAL if done.follow_note and done.followed is None else CONFIRMATION)


@bp.get("/find")
def find_page():
    """The old Find page: what was typed goes to the Add page."""
    args = request.args
    typed = args.get("isbn") or args.get("asin") or " ".join(
        part for part in (args.get("title", "").strip(), args.get("authors", "").strip()) if part)
    return redirect(request.script_root + "/add" + (f"?{urlencode({'q': typed})}" if typed else ""))


@bp.post("/add/get")
def get_it():
    """Get one work as an ebook, an audiobook or both: each becomes its own wanted media on the work (#230)."""
    form = request.form
    back = _safe_back(form.get("back", ""))
    try:
        record = getting.record_of(
            title=form.get("title", ""), authors=form.get("authors", ""), work=form.get("work"), isbn=form.get("isbn"),
            asin=form.get("asin"), series=form.get("series"), series_key=form.get("series_key"),
            series_position=series.parse_place(form.get("series_position")))
        got = getting.get_work(get_session(), web.acting(), record,
                               [part for part in form.get("formats", "").split(",") if part])
    except Refusal as refusal:
        return _refused(refusal, back)
    names = {"book": "ebook", "audiobook": "audiobook"}
    said = "; ".join(f"{names[one.kind]} {one.said}" for one in got)
    notes = " ".join(note for one in got for note in one.notes)
    anchor = "#" + finding.row_id(f"openlibrary:{record.work}" if record.work else None, record.asin) \
        if (record.work or record.asin) else ""
    return redirect_with_flash(request.script_root + back.split("#")[0] + anchor,
                               f"“{record.title}”: {said}.{' ' + notes if notes else ''}")


@bp.get("/add/manual")
def add_manual_page():
    """Add one by hand: the old form, for what no provider knows."""
    return render_template("add_manual.html", error=None, values={"kind": "book", **request.args.to_dict()},
                           kinds=list(MediaKind))


@bp.post("/add/manual")
def add_manual():
    """Add a media by hand: a kind, a title, and whatever else is known."""
    form = request.form
    try:
        made = media.create_media(
            get_session(), web.acting(), kind=form.get("kind", ""), title=form.get("title", ""),
            authors=form.get("authors", ""), description=form.get("description"), wanted=bool(form.get("wanted")),
            identifier_pairs=media.identifier_pairs(isbn=form.get("isbn"), asin=form.get("asin")))
    except Refusal as refusal:
        return _form_page("add_manual.html", refusal, values=form, kinds=list(MediaKind))
    return _to(f"/media/{made.id}", f"Added “{made.title}”.")


@bp.get("/media/<int:media_id>")
def media_page(media_id: int):
    """One media: each field with where it came from, its series, copies and History."""
    view, acting = detail.detail(get_session(), media_id), web.acting()
    session = get_session()
    if view.media.merged_into_id is not None:
        return render_template("media_merged.html", view=view, survivor=media.get(session, view.media.merged_into_id),
                               moved=view.media.merge_record, may_undo=merge.may_undo(acting))
    return render_template("media.html", view=view, schemes=["isbn", "asin"],
                           recycled=recycle.of_media(session, media_id),
                           merged_here=merge.merged_into_here(session, view.media),
                           same_work=getting.siblings(session, view.media),
                           getting=retrieval_wanted.state_of(session, view.media),
                           grab_history=retrieval_wanted.for_media(session, media_id),
                           held_why=retrieval_wanted.held_sentence,
                           cover_choices=covers.candidates(session, view.media),
                           may_merge=merge.may_undo(acting), may_delete=delete.may_delete(acting),
                           may_undo=lambda copy: undo.may_undo_copy(session, acting, copy),
                           may_remove=lambda copy: recycle.may_remove(session, acting, copy),
                           source_grab=lambda copy: recycle.source_grab(session, copy),
                           may_restore=lambda one: recycle.may_restore(acting, one),
                           note=lambda one: recycle.retention_note(session, one))


@bp.get("/media/<int:media_id>/delete")
def delete_page(media_id: int):
    """Say what deleting this book would take, with a tick box (off) that also deletes its files from disk."""
    try:
        plan = delete.preview(get_session(), web.acting(), media_id)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return render_template("media_delete.html", plan=plan)


@bp.post("/media/<int:media_id>/delete")
def delete_post(media_id: int):
    """Delete the book. Its files are deleted only when the box was ticked."""
    try:
        done = delete.delete_media(get_session(), web.acting(), media_id,
                                   delete_files=bool(request.form.get("delete_files")),
                                   also_other_format=bool(request.form.get("also_other_format")))
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to("/", delete.sentence(done))


@bp.get("/media/<int:media_id>/merge")
def merge_page(media_id: int):
    """Pick the media this one is the same book as: a search over the media of its kind."""
    query = request.args.get("q", "")
    try:
        found, rows = merge.candidates(get_session(), web.acting(), media_id, query)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return render_template("merge.html", media=found, rows=rows, query=query, plan=None)


@bp.get("/media/<int:media_id>/merge/<int:into_id>")
def merge_confirm(media_id: int, into_id: int):
    """Say what merging would move, and ask once."""
    try:
        found = merge.preview(get_session(), web.acting(), media_id, into_id)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return render_template("merge.html", media=found.loser, rows=[], query="", plan=found)


@bp.post("/media/<int:media_id>/merge")
def merge_post(media_id: int):
    """Merge this media into the one the form names. Nothing is deleted, and it can be undone."""
    try:
        survivor = merge.merge(get_session(), web.acting(), media_id, request.form.get("into", type=int) or 0)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{survivor.id}", f"Merged into “{survivor.title}”. Everything it had is here now, and the "
                                        "merge can be undone from the merged media's page.")


@bp.post("/media/<int:media_id>/merge/undo")
def merge_undo(media_id: int):
    """Split a merged media from its survivor again: everything the merge moved goes back."""
    try:
        back = merge.undo_merge(get_session(), web.acting(), media_id)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{back.id}", f"Split from the media it was merged into. “{back.title}” has its own copies, "
                                    "identifiers and series back.")


@bp.get("/media/<int:media_id>/edit")
def edit_page(media_id: int):
    found = media.get(get_session(), media_id)
    return render_template("media_edit.html", error=None, media=found, values=detail.form_values(get_session(), found))


@bp.post("/media/<int:media_id>/edit")
def edit(media_id: int):
    """Change the title, authors or description. Each change is a revision; History keeps the old value."""
    form = request.form
    try:
        found = fields.edit(get_session(), web.acting(), media_id, {
            "title": form.get("title", ""), "authors": form.get("authors", ""),
            "description": form.get("description", ""), "narrators": form.get("narrators", ""),
            "publisher": form.get("publisher", ""), "year": form.get("year", ""),
            "language": form.get("language", "")})
    except Refusal as refusal:
        if refusal.code == "media_not_found":
            raise
        return _form_page("media_edit.html", refusal, media=media.get(get_session(), media_id), values=form)
    return _to(f"/media/{found.id}", "Saved. The old values are kept in History.")


@bp.get("/copies/<int:copy_id>/parts/<int:position>")
def download_part(copy_id: int, position: int):
    """Give one file of a held copy back."""
    path, name = files.part_file(get_session(), copy_id, position)
    return send_file(path, as_attachment=True, download_name=name)


@bp.post("/media/<int:media_id>/refresh")
def refresh(media_id: int):
    """Check the media against what a metadata service says about its ISBN; what a member set is kept."""
    try:
        done = metadata.refresh_media(get_session(), web.acting(), media_id, refresh=bool(request.form.get("refresh")))
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    except ProviderUnavailable as outage:
        return _to(f"/media/{media_id}", str(outage), REFUSAL)
    return _to(f"/media/{media_id}", done.say())


@bp.post("/media/<int:media_id>/wanted")
def wanted(media_id: int):
    """Mark a media wanted, or no longer wanted."""
    want = request.form.get("wanted") == "1"
    found = fields.edit(get_session(), web.acting(), media_id, {"wanted": want})
    return _to(f"/media/{found.id}", "Added to the wanted list." if want else "Taken off the wanted list.")


@bp.post("/media/<int:media_id>/fields/<field>/revert")
def revert(media_id: int, field: str):
    """Take a field back to the value before its current one."""
    try:
        found = fields.revert(get_session(), web.acting(), media_id, field)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{found.id}", f"The {field} is back to what it was before.")


@bp.post("/media/<int:media_id>/fields/<field>/use")
def use_value(media_id: int, field: str):
    """Set a field to a value another source claimed (a disputed or waiting one). It is the member's own edit."""
    try:
        found = fields.edit(get_session(), web.acting(), media_id, {field: request.form.get("value", "")})
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{found.id}", f"The {field} is now the one you picked. The old value is kept in History.")


@bp.post("/media/<int:media_id>/identifiers")
def add_identifier(media_id: int):
    """Name the media one more way: an ISBN or an ASIN."""
    try:
        found = media.add_identifier(get_session(), web.acting(), media_id, request.form.get("scheme", ""),
                                     request.form.get("value", ""))
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{found.id}", "Saved the identifier.")


@bp.post("/media/<int:media_id>/series")
def link_series(media_id: int):
    """Put the media in a series, by name, with its place in it."""
    form = request.form
    try:
        linked = series.link(get_session(), web.acting(), media_id, form.get("name", ""),
                             position=series.parse_place(form.get("position")), primary=bool(form.get("primary")))
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{media_id}", f"In the series “{linked.series.name}”.")


@bp.post("/media/<int:media_id>/series/<int:series_id>/remove")
def unlink_series(media_id: int, series_id: int):
    """Take the media out of one series. The series stays."""
    try:
        series.unlink(get_session(), web.acting(), media_id, series_id)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{media_id}", "Taken out of the series. The series stays, and History has the old place.")


@bp.post("/media/<int:media_id>/series/revert")
def revert_series(media_id: int):
    """Take the media's places in series back to what they were before the last change."""
    try:
        series.revert(get_session(), web.acting(), media_id)
    except Refusal as refusal:
        return _refused(refusal, f"/media/{media_id}")
    return _to(f"/media/{media_id}", "The series are back to what they were before.")


__all__ = ["bp"]
