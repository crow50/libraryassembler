"""Roles and the one check behind every admin-only thing (spec 3, 4.1, #84).

There are two roles. An **admin** may also change household settings, connections and members, and run adoption and
relocation. A plain **member** may request, follow, review, organize and undo. The menu, the pages, the API and later
the MCP server all ask the same question through ``may`` and ``require``, so the rule is written once.

Admin-only buttons are hidden from members, not greyed out (spec section 5): the menu asks ``may`` and leaves the
entry out.

An undo is limited by the same rule. A member can undo only what a member could have done, never an admin's root
change or settings change (spec 4.1): ``require_undo`` takes the area of the action that was done. Undo itself is
slice 6; the check is here so it has one place to ask.
"""
from __future__ import annotations

from enum import StrEnum

from ..refusal import Refusal


class Role(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class Area(StrEnum):
    """A part of the library a role may or may not act in. The value is what a refusal calls it."""

    # Admin only (spec 4.1)
    HOUSEHOLD_SETTINGS = "household settings"
    CONNECTIONS = "connections"
    MEMBERS = "members"
    ADOPTION = "adoption"
    RELOCATION = "relocation"
    # Any member
    REQUEST = "requests"
    FOLLOW = "follows"
    REVIEW = "review"
    ORGANIZE = "organization"
    UNDO = "undo"


ADMIN_AREAS = frozenset({Area.HOUSEHOLD_SETTINGS, Area.CONNECTIONS, Area.MEMBERS, Area.ADOPTION, Area.RELOCATION})
MEMBER_AREAS = frozenset(Area) - ADMIN_AREAS


def may(role: Role | str, area: Area) -> bool:
    """Whether someone with this role may act in this area. An admin may do everything a member may."""
    role = Role(role)
    return role is Role.ADMIN or area not in ADMIN_AREAS


def require(role: Role | str, area: Area) -> None:
    """Refuse, with the reason ``role_admin_only``, unless this role may act in this area."""
    if not may(role, area):
        raise Refusal("role_admin_only", {"area": area.value})


def may_undo(role: Role | str, area: Area) -> bool:
    """Whether this role may undo an action that was done in ``area``: a member only what a member could do."""
    return may(role, area)


def require_undo(role: Role | str, area: Area, action: str) -> None:
    """Refuse, with the reason ``undo_admin_only``, an undo of an admin-only action by a plain member.

    ``action`` names what would be undone, as a sentence starts: "Changing the root of the ebook library".
    """
    if not may_undo(role, area):
        raise Refusal("undo_admin_only", {"action": action})


__all__ = ["ADMIN_AREAS", "Area", "MEMBER_AREAS", "Role", "may", "may_undo", "require", "require_undo"]
