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


def _problems(session: Session) -> int:
    from ..retrieval import health  # retrieval imports the library, so it is looked up when needed

    return health.problems(session)


def _suggestions(session: Session) -> int:
    from ..follows import service as follows

    return follows.suggestion_count(session)


def overview(session: Session, member: Member) -> dict:
    admin = may(member.role, Area.HOUSEHOLD_SETTINGS)
    status = roots.status(session)
    return {
        "kinds": [KindStatus(kind, status[kind] is not None) for kind in MediaKind],
        "checklist": checklist.showing(session) if admin else [],
        "admin": admin,
        "problems": _problems(session) if admin else 0,
        "suggestions": _suggestions(session),
    }


__all__ = ["KindStatus", "overview"]
