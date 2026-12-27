"""Settings > Notifications: targets, their events, the test and the delivery log (slice 12, spec 4.13).

Admins only. Each route parses a form, calls the notifications service and redirects with a message. An address is
never filled into a form: the page says set, and a blank leaves it alone.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..members import web
from ..members.roles import Area, require
from ..notifications import service
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("notifications", __name__)
BASE = "/settings/notifications"


@bp.before_request
def admins_only():
    require(web.acting().role, Area.HOUSEHOLD_SETTINGS)


def _back(message: str, category: str = CONFIRMATION, anchor: str = ""):
    return redirect_with_flash(f"{request.script_root}{BASE}{anchor}", message, category)


def _events():
    return request.form.getlist("events")


def _said(target) -> str:
    from .. import reasons

    if target.state == "off" and target.reason_code:
        return " It is switched off: " + reasons.sentence(target.reason_code, target.reason_details or {})
    return " The test message was sent."


@bp.get(BASE)
def page():
    session = get_session()
    found = service.targets(session)
    log = {item.id: service.deliveries(session, item.id, 15) for item in found}
    waiting = {item.id: service.queued(session, item.id) for item in found}
    return render_template("settings_notifications.html", targets=found, choices=service.event_choices(),
                           why=service.why, links=service.links_work(), log=log, waiting=waiting)


@bp.post(BASE)
def add():
    try:
        added = service.add_target(get_session(), web.acting(), name=request.form.get("name", ""),
                                   address=request.form.get("address", ""), events=_events())
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    return _back(f"Added “{added.name}”." + _said(added), CONFIRMATION, f"#target-{added.id}")


@bp.post(f"{BASE}/<int:target_id>")
def edit(target_id: int):
    try:
        changed = service.edit_target(get_session(), web.acting(), target_id, name=request.form.get("name", ""),
                                      address=request.form.get("address", ""), events=_events())
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL, f"#target-{target_id}")
    return _back("Saved." + (_said(changed) if request.form.get("address", "").strip() else ""), CONFIRMATION,
                 f"#target-{target_id}")


@bp.post(f"{BASE}/<int:target_id>/test")
def test(target_id: int):
    try:
        target, passed = service.test_target(get_session(), web.acting(), target_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    return _back(f"The test message to “{target.name}” was sent." if passed else
                 f"The test message to “{target.name}” failed." + _said(target), CONFIRMATION if passed else REFUSAL,
                 f"#target-{target_id}")


@bp.post(f"{BASE}/<int:target_id>/enabled")
def enabled(target_id: int):
    on = request.form.get("enabled") == "1"
    try:
        target = service.set_enabled(get_session(), web.acting(), target_id, on)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    return _back(f"“{target.name}” is switched {'on' if on else 'off'}." + (_said(target) if on else ""),
                 CONFIRMATION, f"#target-{target_id}")


@bp.post(f"{BASE}/<int:target_id>/remove")
def remove(target_id: int):
    try:
        service.remove_target(get_session(), web.acting(), target_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    return _back("Removed.")
