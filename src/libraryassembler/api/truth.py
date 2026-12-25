"""The truth-discovery endpoints' answers (#178): how far each source is trusted. Admin keys only."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..members.roles import Area, require
from ..members.service import Acting
from ..truth import nightly, trust
from .schemas import TrustList, TrustOut, TruthRunOut


def trust_list(session: Session, acting: Acting) -> TrustList:
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    return TrustList(items=[
        TrustOut(source=row.source, field=row.field, trust=row.value, seed=row.seed, claims=row.claims,
                 computed_at=row.computed_at.isoformat() if row.computed_at else None)
        for row in trust.listing(session)])


def run_now(session: Session, acting: Acting) -> TruthRunOut:
    """Run truth discovery now, as the member (or the command line) who asked."""
    require(acting.role, Area.HOUSEHOLD_SETTINGS)
    done = nightly.run(session, acting.actor, through=acting.through)
    return TruthRunOut(scores=done.scores, media=done.media, changed=done.changed, waiting=done.waiting,
                       disputed=done.disputed)


__all__ = ["run_now", "trust_list"]
