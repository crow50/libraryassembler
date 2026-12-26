"""Retrieval: getting the media the household wants (spec 4.6, slice 8).

This package holds the connections retrieval needs (indexers, download clients and their path mappings), and in later
tickets the search, the judging of releases and the grabs. Everything is behind the service layer: pages and the API
call it, and nothing here holds a route.
"""
from __future__ import annotations

from . import connections, indexers, models

indexers.register()  # the indexer connection test is the one saving an indexer runs

__all__ = ["connections", "indexers", "models"]
