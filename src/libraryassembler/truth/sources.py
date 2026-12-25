"""The sources truth discovery weighs, and the trust each starts with (ADR 0008, ADR 0003's amendment, spec section 8).

A **source** is anyone who claims a value for a metadata field: a metadata provider, embedded file metadata, or a
Calibre record. Each is an agent of kind service on the provenance spine, so a trust score can be attributed to it.
(In the glossary a *source* is also where media comes from: Usenet, torrent, upload. This is not that; the module and
its callers say "claimant" or name the service where it could be confused.)
"""
from __future__ import annotations

from ..metadata.audnexus import NAME as AUDNEXUS
from ..metadata.openlibrary import NAME as OPEN_LIBRARY
from ..provenance import recording
from ..provenance.recording import Who
from . import facts

HARDCOVER = "Hardcover"
#: What a file says about itself, read at identification (an EPUB's package document, an audiobook's tags).
EMBEDDED_FILE_METADATA = "Embedded file metadata"
#: A Calibre ``metadata.db`` or OPF read during adoption (slice 11).
CALIBRE_RECORD = "Calibre record"

#: Spec section 8: trust seeds, the same for every field until a nightly run has learned better.
SEEDS: dict[str, float] = {
    HARDCOVER: 0.9, AUDNEXUS: 0.8, OPEN_LIBRARY: 0.7, EMBEDDED_FILE_METADATA: 0.8, CALIBRE_RECORD: 0.8,
}
#: A claimant the library has no seed for (a provider added later) starts at the lowest seed.
UNKNOWN_SEED = min(SEEDS.values())
#: The fields trust is kept for: one score per source and field.
FIELDS = facts.FIELDS


def seed(source: str) -> float:
    return SEEDS.get(source, UNKNOWN_SEED)


def who(source: str) -> Who:
    """The source as a spine agent, an external service named as it is shown in History."""
    return recording.service(source)


__all__ = ["CALIBRE_RECORD", "EMBEDDED_FILE_METADATA", "FIELDS", "HARDCOVER", "SEEDS", "UNKNOWN_SEED", "seed", "who"]
