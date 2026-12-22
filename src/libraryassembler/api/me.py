"""``GET /api/v1/me``: the first call that needs a key, and the one that says whom a key acts as."""
from __future__ import annotations

from ..members.keys import Authenticated
from .schemas import KeyOut, MeResponse, MemberOut


def describe(auth: Authenticated) -> MeResponse:
    return MeResponse(member=MemberOut(name=auth.member.name, role=auth.member.role),
                      key=KeyOut(key_id=auth.key_id, label=auth.label, scope=auth.scope.value,
                                 expires_at=auth.expires_at.isoformat() if auth.expires_at else None))


__all__ = ["describe"]
