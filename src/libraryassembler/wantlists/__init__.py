"""Want lists: a household gives the library a list of books it wants, and the library reads, matches and (once a
person confirms) wants them (spec 4.7, slice 9)."""
from __future__ import annotations

from . import matching, models, parse, queue, service

__all__ = ["matching", "models", "parse", "queue", "service"]
