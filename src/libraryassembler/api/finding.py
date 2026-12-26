"""The works search's answer (#229): the same groups and states the Add page shows."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..finding import search as finding
from ..finding import wholeseries
from ..members.service import Acting
from .schemas import (FormatStateOut, SeriesGetOut, SeriesGetPartOut, SeriesGroupOut, WorkOut,
                      WorksSearchOut)


def _state(state: finding.FormatState) -> FormatStateOut:
    return FormatStateOut(state=state.code, label=state.label, media_id=state.media_id, detail=state.detail)


def work_out(hit: finding.Hit) -> WorkOut:
    return WorkOut(work=hit.work, title=hit.title, authors=hit.authors, year=hit.year, isbn=hit.isbn, asin=hit.asin,
                   series=hit.record.series, position=hit.position, formats=list(hit.formats),
                   ebook=_state(hit.ebook), audiobook=_state(hit.audiobook))


def search(session: Session, acting: Acting, query: str, refresh: bool) -> WorksSearchOut:
    found = finding.search(session, acting, query, refresh=refresh)
    return WorksSearchOut(
        query=found.query, typed=found.typed.value, from_cache=found.from_cache,
        series=[SeriesGroupOut(series_key=group.key, name=group.name, authors=group.authors, whole=group.whole,
                               found=sorted(group.found), works=[work_out(hit) for hit in group.hits])
                for group in found.groups],
        works=[work_out(hit) for hit in found.works], collections=[work_out(hit) for hit in found.collections],
        notes=found.notes)


def get_series(session: Session, acting: Acting, series_key: str, formats: list[str]) -> SeriesGetOut:
    made = wholeseries.confirm(session, acting, series_key, formats)
    group = wholeseries.plan(session, acting, series_key, formats).group  # the cache: confirm just read it
    return SeriesGetOut(name=group.name, series_key=group.key, parts=[
        SeriesGetPartOut(kind=part.kind, queued=len(part.to_get), held=len(part.held),
                         already_wanted=len(part.wanted), want_list_id=list_id) for part, list_id in made])


__all__ = ["get_series", "search", "work_out"]
