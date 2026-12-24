"""The household switch that turns the API off (spec 4.15, ADR 0009, #92).

One household setting, ``api_enabled``, on by default and changed by an admin on the System page (so it is recorded in
History like any setting). When it is off, every API call that needs a key is refused with the reason
``api_switched_off`` before the key is even looked at: a valid key, a revoked one and none at all get the same answer,
and a wrong key is not counted against its address, since nothing was tried. The two open routes, the health check and
the API document, keep answering, so a monitor can still tell the library is up. The pages are not affected; members
can still make and revoke keys, which then do nothing until it is switched on again.

The MCP server (slice 14) is a third front over the same keys and must ask ``enabled`` too.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..settings import service

KEY = "api_enabled"


def enabled(session: Session) -> bool:
    """Whether the API is on. It is, until an admin switches it off."""
    return bool(service.get(session, KEY))


__all__ = ["KEY", "enabled"]
