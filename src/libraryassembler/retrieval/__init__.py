"""Retrieval: getting the media the household wants (spec 4.6, slice 8).

This package holds the connections retrieval needs (indexers, download clients and their path mappings), and in later
tickets the search, the judging of releases and the grabs. Everything is behind the service layer: pages and the API
call it, and nothing here holds a route.
"""
from __future__ import annotations

from . import clients, connections, grabs, indexers, judge, models

# The connection tests that saving an indexer or a client runs.
indexers.register()
clients.register()

__all__ = ["clients", "connections", "grabs", "indexers", "judge", "models"]
