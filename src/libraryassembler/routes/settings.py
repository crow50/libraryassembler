"""The Settings pages: an index, and one page for each group of household settings. Admins only (spec section 5)."""
from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

from flask import Blueprint, abort, current_app, render_template, request

from ..database import get_session
from ..library import bulk, folders, roots
from ..library.kinds import MediaKind
from ..members import web
from ..members.roles import Area, require
from ..refusal import Refusal
from ..retrieval import connections, health
from .. import backups, system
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


@bp.get("/settings/health")
def health_page():
    """Settings > Health: every indexer, client, Prowlarr and provider, with its state and why it is not well."""
    return render_template("settings_health.html", items=health.connections_of(get_session()),
                           problems=health.problems(get_session()))


@bp.get("/settings/system")
def system_page():
    """Settings > System: the configuration as it was read (read-only), the running version, the data directory's
    warnings, how to back up, and the settings of the System group."""
    config, session = current_app.config["APP_CONFIG"], get_session()
    ok, error = backups.last(session)
    return render_template("settings_system.html", info=system.describe(config), group=GROUPS["system"],
                           views=service.group_views(session, "system"), backups=backups.listing(session, config),
                           backup_folder=backups.folder_if_any(session, config),
                           last_ok=datetime.fromisoformat(ok) if ok else None, last_error=error)


@bp.post("/settings/system/backup")
def back_up_now():
    """Back up now: the same routine as the command and the schedule. The backup is never offered for download."""
    try:
        done = backups.run(get_session(), web.acting(), current_app.config["APP_CONFIG"])
    except Refusal as refusal:
        return redirect_with_flash(f"{request.script_root}/settings/system#backup", refusal.detail, REFUSAL)
    note = f" {done.database_note}" if done.database_note else ""
    return redirect_with_flash(f"{request.script_root}/settings/system#backup",
                               f"Backed up to {done.folder.name}.{note}", CONFIRMATION)


def _kind() -> MediaKind:
    try:
        return MediaKind(request.values.get("kind", "book"))
    except ValueError:
        return MediaKind.BOOK


@bp.get("/settings/library/folders")
def folder_page():
    """Browse the server's folders to choose a root. Starts at the kind's root, or the home folder."""
    kind = _kind()
    path = request.args.get("path") or str(folders.start_path(get_session(), kind))
    return render_template("folders.html", kind=kind, view=folders.listing(path))


@bp.post("/settings/library/folders/create")
def folder_create():
    """Make a folder inside the one being looked at, then look inside it."""
    kind = _kind()
    try:
        made = folders.create(request.form.get("path", ""), request.form.get("name", ""))
    except Refusal as refusal:
        return redirect_with_flash(f"{request.script_root}/settings/library/folders?kind={kind.value}&path="
                                   f"{quote(request.form.get('path', '/'))}", refusal.detail, REFUSAL)
    where = f"{request.script_root}/settings/library/folders?kind={kind.value}&path={quote(str(made))}"
    return redirect_with_flash(where, f"Made “{made.name}”.", CONFIRMATION)


@bp.post("/settings/library/folders/use")
def folder_use():
    """Save the folder as the kind's root, with every check a typed root gets (exists, writable, hardlink, apart)."""
    kind, chosen = _kind(), request.form.get("path", "")
    try:
        service.change(get_session(), web.acting(), {roots.root_key(kind): chosen})
    except Refusal as refusal:
        where = f"{request.script_root}/settings/library/folders?kind={kind.value}&path={quote(chosen)}"
        return redirect_with_flash(where, refusal.detail, REFUSAL)
    return redirect_with_flash(f"{request.script_root}/settings/library", f"The {kind.noun} root is now {chosen}.",
                               CONFIRMATION)


@bp.get("/settings/<group>")
def group_page(group: str):
    """One group's settings, with a plain form."""
    if group not in GROUPS or not registry.in_group(group):
        abort(404)
    if group == "downloading":
        return render_template("settings_downloading.html", group=GROUPS[group],
                               views=service.group_views(get_session(), group), **connections.page(get_session()))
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
    job = bulk.layout_changed(get_session(), web.acting(), changed)
    if job is not None:
        message += (f" Held copies stay where they are: a preview of moving them to the new layout is being built "
                    f"(job {job.id}, at /bulk/{job.id}).")
    return redirect_with_flash(where, message, CONFIRMATION)


__all__ = ["bp"]
