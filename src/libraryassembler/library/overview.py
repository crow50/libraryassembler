"""What the home page shows: for everybody, whether each kind is set up; for admins, the setup checklist."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..members.models import Member
from ..members.roles import Area, may
from . import checklist, roots
from .kinds import MediaKind


@dataclass(frozen=True, slots=True)
class KindStatus:
    kind: MediaKind
    set_up: bool


def overview(session: Session, member: Member) -> dict:
    admin = may(member.role, Area.HOUSEHOLD_SETTINGS)
    status = roots.status(session)
    return {
        "kinds": [KindStatus(kind, status[kind] is not None) for kind in MediaKind],
        "checklist": checklist.showing(session) if admin else [],
        "admin": admin,
    }


__all__ = ["KindStatus", "overview"]
