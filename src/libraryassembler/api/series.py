"""The series endpoints' answers: a service's series rendered as the API's models (#136)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..api.schemas import PageParams
from ..library import series as service
from ..library.models import Series
from ..members.service import Acting
from .schemas import MediaOut, SeriesEntryOut, SeriesLinkIn, SeriesLinkOut, SeriesOut, SeriesPage


def render(series: Series) -> SeriesOut:
    return SeriesOut(
        id=series.id, name=series.name, hardcover_id=series.hardcover_id, audnexus_asin=series.audnexus_asin,
        entries=[SeriesEntryOut(media_id=entry.media_id, title=entry.media.title, kind=entry.media.kind,
                                position=entry.position, position_end=entry.position_end, primary=entry.is_primary)
                 for entry in service.entries(series)])


def listing(session: Session, params: PageParams) -> SeriesPage:
    page = service.list_series(session, params)
    return SeriesPage(items=[render(series) for series in page.items], next_cursor=page.next_cursor)


def one(session: Session, series_id: int) -> SeriesOut:
    return render(service.get(session, series_id))


def link(session: Session, acting: Acting, media_id: int, body: SeriesLinkIn) -> SeriesLinkOut:
    linked = service.link(session, acting, media_id, body.name, hardcover_id=body.hardcover_id,
                          audnexus_asin=body.audnexus_asin, position=body.position, position_end=body.position_end,
                          primary=body.primary)
    return SeriesLinkOut(series=render(linked.series), matched_by=linked.matched_by.value)


def unlink(session: Session, acting: Acting, media_id: int, series_id: int) -> MediaOut:
    from . import media as media_api

    return media_api.render(service.unlink(session, acting, media_id, series_id), session)


def revert(session: Session, acting: Acting, media_id: int) -> MediaOut:
    from . import media as media_api

    return media_api.render(service.revert(session, acting, media_id), session)


__all__ = ["link", "listing", "one", "render", "revert", "unlink"]
