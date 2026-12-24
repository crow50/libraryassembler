"""Settings pages for the household's members: add, role, reset a password, remove. Admins only.

Each route parses the form, calls a service (which checks the role) and redirects with a message.
"""
from __future__ import annotations

from flask import Blueprint, render_template, request

from ..database import get_session
from ..members import keys, service, web
from ..members.passwords import hash_new
from ..members.roles import Role
from ..refusal import Refusal
from ..ui import CONFIRMATION, REFUSAL, redirect_with_flash

bp = Blueprint("members", __name__)


@bp.before_request
def admins_only():
    """Everything here is for admins: anybody else is refused with the reason, whether they read or post."""
    service.require_admin(web.acting())


def _back(message: str, category: str = CONFIRMATION):
    return redirect_with_flash(request.script_root + "/settings/members", message, category)


@bp.get("/settings/members")
def members_page():
    """Who is in the household, with what each admin may do about them."""
    return render_template("members.html", members=service.members_for_admin(get_session(), web.acting()),
                           roles=list(Role), keys=keys.all_keys(get_session(), web.acting()),
                           removed=service.removed_members(get_session(), web.acting()))


@bp.post("/settings/members")
def add_member():
    """Add a member with a name, a role and a first password they can change."""
    form = request.form
    try:
        member = service.create_member(get_session(), web.acting(), name=form.get("name", ""),
                                       role=form.get("role", "member"),
                                       password_hash=hash_new(form.get("password", "")))
    except (Refusal, ValueError) as refusal:
        return _back(getattr(refusal, "detail", "That role does not exist."), REFUSAL)
    return _back(f"{member.name} is now a member.")


@bp.post("/settings/members/<int:member_id>/restore")
def restore_member(member_id: int):
    """Bring a removed member back with a new password. Their history is theirs again; their keys stay revoked."""
    try:
        member = service.restore_member(get_session(), web.acting(), member_id,
                                        hash_new(request.form.get("password", "")))
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    return _back(f"{member.name} is back, with the password you gave. Their old API keys stay revoked.")


@bp.post("/settings/members/<int:member_id>/role")
def change_role(member_id: int):
    """Make a member an admin or a plain member. The last admin stays one."""
    try:
        member = service.change_role(get_session(), web.acting(), member_id, request.form.get("role", ""))
    except (Refusal, ValueError) as refusal:
        return _back(getattr(refusal, "detail", "That role does not exist."), REFUSAL)
    return _back(f"{member.name} is now {'an admin' if member.is_admin else 'a plain member'}.")


@bp.post("/settings/members/<int:member_id>/password")
def reset_password(member_id: int):
    """Set a member's password. They are signed out everywhere, this admin's own session aside."""
    try:
        member = service.reset_password(get_session(), web.acting(), member_id, request.form.get("password", ""))
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    web.keep_signed_in(member)
    return _back(f"{member.name}'s password is reset and they are signed out everywhere.")


@bp.post("/settings/members/keys/<int:pk>/revoke")
def revoke_key(pk: int):
    """Revoke any member's key. An admin sees the label, scope, last use and expiry, never the key."""
    info = keys.revoke_key(get_session(), web.acting(), pk)
    return _back(f"{info.member_name}'s key “{info.label}” is revoked.")


@bp.get("/settings/members/<int:member_id>/remove")
def confirm_removal(member_id: int):
    """Ask before removing a member: it signs them out and they stay in History as a name."""
    return render_template("member_remove.html", member=service.get(get_session(), member_id))


@bp.post("/settings/members/<int:member_id>/remove")
def remove_member(member_id: int):
    """Remove a member. The last admin cannot be removed."""
    try:
        member = service.remove_member(get_session(), web.acting(), member_id)
    except Refusal as refusal:
        return _back(refusal.detail, REFUSAL)
    return _back(f"{member.name} is removed. They stay in History as a name.")


__all__ = ["bp"]
