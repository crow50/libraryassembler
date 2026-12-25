"""Settings > Downloading: the indexers, download clients and path mappings retrieval uses (slice 8, #199).

Admins only (the settings blueprint's rule is repeated here, because this blueprint is its own). Each route parses a
form, calls the connections service and redirects with a message. A key or password is never filled into a form: the
page says set or not set, and a blank leaves it alone.
"""
from __future__ import annotations

from flask import Blueprint, request

from ..database import get_session
from ..members import web
from ..members.roles import Area, require
from ..refusal import Refusal
from ..retrieval import connections
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("downloading", __name__)
BASE = "/settings/downloading"


@bp.before_request
def admins_only():
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)


def _back(message: str, category: str = CONFIRMATION, anchor: str = ""):
    return redirect_with_flash(f"{request.script_root}{BASE}{anchor}", message, category)


def _said(connection) -> str:
    """What to add to "Saved." about a connection's state: nothing to say when all is well."""
    from .. import reasons

    if connection.state == "off" and connection.reason_code:
        return " It is switched off: " + reasons.sentence(connection.reason_code, connection.reason_details or {})
    if connection.state == "untested":
        return " It has not been tried yet. Use Test it."
    return ""


@bp.post(f"{BASE}/prowlarr/read")
def read_prowlarr():
    """Read Prowlarr's list of indexers now, instead of waiting for the daily read."""
    done = connections.read_prowlarr(get_session(), web.acting())
    if done.skipped:
        return _back("Set Prowlarr's address and API key first, and save them.", REFUSAL, "#indexers")
    if done.error:
        return _back(f"Prowlarr could not be read: {done.error}.", REFUSAL, "#indexers")
    return _back(f"Read Prowlarr: {done.added} new, {done.updated} changed, {done.gone} gone.", CONFIRMATION,
                 "#indexers")


@bp.post(f"{BASE}/indexers")
def add_indexer():
    form = request.form
    try:
        added = connections.add_indexer(
            get_session(), web.acting(), name=form.get("name", ""), protocol=form.get("protocol", ""),
            url=form.get("url", ""), api_key=form.get("api_key"), priority=form.get("priority") or 25,
            automatic=bool(form.get("automatic")), interactive=bool(form.get("interactive")),
            book_categories=form.get("book_categories"), audiobook_categories=form.get("audiobook_categories"),
            seed_ratio=form.get("seed_ratio"), seed_days=form.get("seed_days"))
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#indexers")
    return _back(f"Added the indexer “{added.name}”." + _said(added), CONFIRMATION, "#indexers")


@bp.post(f"{BASE}/indexers/<int:indexer_id>")
def edit_indexer(indexer_id: int):
    form = request.form
    try:
        done = connections.edit_indexer(
            get_session(), web.acting(), indexer_id, name=form.get("name", ""), url=form.get("url", ""),
            api_key=form.get("api_key"), clear_api_key=bool(form.get("clear_api_key")),
            priority=form.get("priority") or 25, automatic=bool(form.get("automatic")),
            interactive=bool(form.get("interactive")), book_categories=form.get("book_categories"),
            audiobook_categories=form.get("audiobook_categories"),
            **({"seed_ratio": form.get("seed_ratio"), "seed_days": form.get("seed_days")}
               if "seed_ratio" in form else {}))
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#indexers")
    return _back(f"Saved the indexer “{done.name}”." + _said(done), CONFIRMATION, "#indexers")


@bp.post(f"{BASE}/indexers/<int:indexer_id>/switch")
def switch_indexer(indexer_id: int):
    try:
        done = connections.set_indexer_enabled(get_session(), web.acting(), indexer_id,
                                               request.form.get("enabled") == "1")
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#indexers")
    return _back(f"“{done.name}” is {'on' if done.state != 'off' else 'off'}." + _said(done), CONFIRMATION, "#indexers")


@bp.post(f"{BASE}/indexers/<int:indexer_id>/remove")
def remove_indexer(indexer_id: int):
    try:
        connections.remove_indexer(get_session(), web.acting(), indexer_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#indexers")
    return _back("Removed the indexer.", CONFIRMATION, "#indexers")


@bp.post(f"{BASE}/clients")
def add_client():
    form = request.form
    try:
        added = connections.add_client(
            get_session(), web.acting(), name=form.get("name", ""), type=form.get("type", ""), url=form.get("url", ""),
            api_key=form.get("api_key"), username=form.get("username"), password=form.get("password"),
            category=form.get("category"), priority=form.get("priority") or 25)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#clients")
    return _back(f"Added the download client “{added.name}”." + _said(added), CONFIRMATION, "#clients")


@bp.post(f"{BASE}/clients/<int:client_id>")
def edit_client(client_id: int):
    form = request.form
    try:
        done = connections.edit_client(
            get_session(), web.acting(), client_id, name=form.get("name", ""), url=form.get("url", ""),
            api_key=form.get("api_key"), clear_api_key=bool(form.get("clear_api_key")),
            username=form.get("username"), password=form.get("password"),
            clear_password=bool(form.get("clear_password")), category=form.get("category"),
            priority=form.get("priority") or 25)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#clients")
    return _back(f"Saved the download client “{done.name}”." + _said(done), CONFIRMATION, "#clients")


@bp.post(f"{BASE}/clients/<int:client_id>/switch")
def switch_client(client_id: int):
    try:
        done = connections.set_client_enabled(get_session(), web.acting(), client_id,
                                              request.form.get("enabled") == "1")
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#clients")
    return _back(f"“{done.name}” is {'on' if done.enabled else 'off'}." + _said(done), CONFIRMATION, "#clients")


@bp.post(f"{BASE}/clients/<int:client_id>/remove")
def remove_client(client_id: int):
    try:
        connections.remove_client(get_session(), web.acting(), client_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#clients")
    return _back("Removed the download client and its path mappings.", CONFIRMATION, "#clients")


@bp.post(f"{BASE}/clients/<int:client_id>/mappings")
def add_mapping(client_id: int):
    try:
        connections.add_mapping(get_session(), web.acting(), client_id, request.form.get("client_path", ""),
                                request.form.get("library_path", ""))
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#clients")
    return _back("Added the path mapping.", CONFIRMATION, "#clients")


@bp.post(f"{BASE}/mappings/<int:mapping_id>/remove")
def remove_mapping(mapping_id: int):
    try:
        connections.remove_mapping(get_session(), web.acting(), mapping_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, "#clients")
    return _back("Removed the path mapping.", CONFIRMATION, "#clients")


@bp.post(f"{BASE}/<kind>/<int:connection_id>/test")
def test_connection(kind: str, connection_id: int):
    """Try a saved connection again. Says so when its adapter does not exist yet."""
    from .. import reasons

    where = "#indexers" if kind == "indexers" else "#clients"
    try:
        result = connections.test(get_session(), web.acting(), "indexer" if kind == "indexers" else "client",
                                  connection_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, where)
    if result is None:
        return _back("There is nothing to test it with yet: the adapter for this kind of connection is not built.",
                     CONFIRMATION, where)
    if result.ok:
        return _back("It answered." + "".join(f" Note: {warning}" for warning in result.warnings), CONFIRMATION, where)
    said = reasons.sentence(result.code or "connection_off_failed_test_on_save", dict(result.details or {}))
    return _back("It did not pass: " + said, REFUSAL, where)


__all__ = ["bp"]
