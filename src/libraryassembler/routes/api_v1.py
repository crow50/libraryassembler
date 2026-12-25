"""The /api/v1 routes. Each parses the request, calls a service and renders; none holds logic."""
from __future__ import annotations

from flask import Blueprint, current_app, request
from spectree import Response

from .. import health, version
from ..api import me
from ..api import arrivals as arrivals_api
from ..api import history as history_api
from ..api import lookup as lookup_api
from ..api import media as media_api
from ..api import recycle as recycle_api
from ..api import series as series_api
from ..api import truth as truth_api
from ..api.schemas import (ArrivalOut, ArrivalPage, AuthorOut, AuthorQuery, HealthResponse, HistoryPage,
                           HistoryQuery, ItemOut, LookupOut, LookupQuery, MediaIn, MediaListQuery, MediaOut,
                           MediaPage, MediaPatch, MergeIn, MeResponse, PageParams, ProblemDetails, RecycledOut,
                           RecycledPage,
                           RefreshIn, RefreshOut, RemoveQuery, SeriesLinkIn, SeriesLinkOut, SeriesOut, SeriesPage,
                           TrustList, TruthRunOut)
from ..api.spec import PREFIX, spec
from ..database import get_session
from ..members import web
from ..members.sessions import public

bp = Blueprint("api_v1", __name__, url_prefix=PREFIX)


@bp.get("/health")
@public
@spec.validate(resp=Response(HTTP_200=HealthResponse, HTTP_500=ProblemDetails), tags=["system"],
               force_resp_serialize=True, operation_id="getHealth")
def get_health():
    """Say whether the library and its database answer."""
    return HealthResponse(status=health.check(get_session()).status, version=version.current().text)


@bp.get("/me")
@spec.validate(resp=Response(HTTP_200=MeResponse, HTTP_401=ProblemDetails, HTTP_429=ProblemDetails), tags=["system"],
               force_resp_serialize=True, operation_id="getMe")
def get_me():
    """Say who the call is made as: the member, with the role they have now, and the key it came through."""
    return me.describe(web.current_key())


@bp.get("/media")
@spec.validate(query=MediaListQuery, resp=Response(HTTP_200=MediaPage, HTTP_400=ProblemDetails,
                                                   HTTP_401=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="listMedia")
def list_media(query: MediaListQuery):
    """List the library's media, in the order they were made, one page at a time. Filter by kind."""
    return media_api.listing(get_session(), query)


@bp.get("/media/<int:media_id>")
@spec.validate(resp=Response(HTTP_200=MediaOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="getMedia")
def get_media(media_id: int):
    """One media with its identifiers and copies."""
    return media_api.one(get_session(), media_id)


@bp.post("/media")
@spec.validate(json=MediaIn, resp=Response(HTTP_201=MediaOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                           HTTP_403=ProblemDetails, HTTP_409=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="createMedia")
def create_media(json: MediaIn):
    """Add a media by hand. Needs a read-write key. An identifier another media already has is refused (409)."""
    return media_api.create(get_session(), web.acting(), json), 201


@bp.patch("/media/<int:media_id>")
@spec.validate(json=MediaPatch, resp=Response(HTTP_200=MediaOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                              HTTP_403=ProblemDetails, HTTP_404=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="editMedia")
def edit_media(media_id: int, json: MediaPatch):
    """Change a media's title, authors, description or wanted flag (a read-write key). Each change is a revision."""
    return media_api.patch(get_session(), web.acting(), media_id, json)


@bp.post("/media/<int:media_id>/fields/<field>/revert")
@spec.validate(resp=Response(HTTP_200=MediaOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                             HTTP_403=ProblemDetails, HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["media"], force_resp_serialize=True, operation_id="revertMediaField")
def revert_media_field(media_id: int, field: str):
    """Take one field back to the value before its current one (a read-write key). The value stays in History."""
    return media_api.revert(get_session(), web.acting(), media_id, field)


@bp.post("/media/<int:media_id>/merge")
@spec.validate(json=MergeIn, resp=Response(HTTP_200=MediaOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                           HTTP_403=ProblemDetails, HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["media"], force_resp_serialize=True, operation_id="mergeMedia")
def merge_media(media_id: int, json: MergeIn):
    """Merge this media into another of the same kind (an admin's read-write key). Its copies, identifiers, series
    places and wanted flag move to `into`; it stays as a hidden record (`merged_into`) and nothing is deleted. The
    answer is the survivor. Refused, changing nothing: itself (`merge_same_media`), another kind
    (`merge_kind_differs`), either already merged (`media_merged`), not an admin (`merge_admin_only`)."""
    return media_api.merge(get_session(), web.acting(), media_id, json.into)


@bp.post("/media/<int:media_id>/merge/undo")
@spec.validate(resp=Response(HTTP_200=MediaOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="undoMerge")
def undo_media_merge(media_id: int):
    """Split a merged media from its survivor (an admin's read-write key): every row the merge moved goes back where
    it was. The answer is the media that is back. Refused, changing nothing, when it is not merged
    (`merge_not_merged`) or its survivor was itself merged since (`merge_undo_blocked`)."""
    return media_api.undo_merge(get_session(), web.acting(), media_id)


@bp.post("/media/<int:media_id>/series")
@spec.validate(json=SeriesLinkIn, resp=Response(HTTP_200=SeriesLinkOut, HTTP_400=ProblemDetails,
                                                HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                                                HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["series"], force_resp_serialize=True, operation_id="linkMediaToSeries")
def link_media_to_series(media_id: int, json: SeriesLinkIn):
    """Put a media in a series (a read-write key). The series is found by the library's rule or made; never merged."""
    return series_api.link(get_session(), web.acting(), media_id, json)


@bp.get("/series")
@spec.validate(query=PageParams, resp=Response(HTTP_200=SeriesPage, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails),
               tags=["series"], force_resp_serialize=True, operation_id="listSeries")
def list_series(query: PageParams):
    """List the series in the order they were made, one page at a time, each with its entries in reading order."""
    return series_api.listing(get_session(), query)


@bp.get("/series/<int:series_id>")
@spec.validate(resp=Response(HTTP_200=SeriesOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails), tags=["series"],
               force_resp_serialize=True, operation_id="getSeries")
def get_series(series_id: int):
    """One series with its entries in reading order."""
    return series_api.one(get_session(), series_id)


@bp.get("/lookup")
@spec.validate(query=LookupQuery, resp=Response(HTTP_200=LookupOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                                HTTP_409=ProblemDetails, HTTP_503=ProblemDetails),
               tags=["metadata"], force_resp_serialize=True, operation_id="lookUpBook")
def look_up(query: LookupQuery):
    """Ask the metadata services about an ISBN, or a title and authors. Answers are cached for 90 days."""
    return lookup_api.lookup(get_session(), web.acting(), query)


@bp.post("/media/<int:media_id>/refresh")
@spec.validate(json=RefreshIn, resp=Response(HTTP_200=RefreshOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                             HTTP_403=ProblemDetails, HTTP_404=ProblemDetails,
                                             HTTP_409=ProblemDetails, HTTP_503=ProblemDetails),
               tags=["metadata"], force_resp_serialize=True, operation_id="refreshMedia")
def refresh_media(media_id: int, json: RefreshIn):
    """Check a media against what a service says about its ISBN (a read-write key). A field a member set is kept."""
    return lookup_api.refresh(get_session(), web.acting(), media_id, json)


@bp.get("/arrivals")
@spec.validate(query=PageParams, resp=Response(HTTP_200=ArrivalPage, HTTP_400=ProblemDetails,
                                               HTTP_401=ProblemDetails), tags=["ingestion"],
               force_resp_serialize=True, operation_id="listArrivals")
def list_arrivals(query: PageParams):
    """List arrivals, newest first, each with its items, their state and the reason one waits or failed."""
    return arrivals_api.listing(get_session(), query)


@bp.post("/arrivals")
@spec.validate(resp=Response(HTTP_201=ArrivalOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                             HTTP_403=ProblemDetails, HTTP_409=ProblemDetails, HTTP_413=ProblemDetails),
               tags=["ingestion"], force_resp_serialize=True, operation_id="uploadArrival")
def upload_arrival():
    """Upload files (a read-write key). Multipart form data: `kind` (book or audiobook) and one or more `files`. They
    are received, identified and placed as on the Upload page; the answer lists the items, and why any waits."""
    files = [(file.filename or "", file.stream) for file in request.files.getlist("files") if file.filename]
    return arrivals_api.upload(get_session(), web.acting(), request.form.get("kind", ""), files), 201


@bp.get("/arrivals/<int:arrival_id>")
@spec.validate(resp=Response(HTTP_200=ArrivalOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails),
               tags=["ingestion"], force_resp_serialize=True, operation_id="getArrival")
def get_arrival(arrival_id: int):
    """One arrival with its items and their files and hashes."""
    return arrivals_api.one(get_session(), arrival_id)


@bp.post("/arrivals/<int:arrival_id>/undo")
@spec.validate(resp=Response(HTTP_200=ArrivalOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["ingestion"],
               force_resp_serialize=True, operation_id="undoArrival")
def undo_arrival(arrival_id: int):
    """Take back every copy an arrival placed (a read-write key). Refused, changing nothing, if a file changed or its
    original place is taken."""
    return arrivals_api.undo_arrival(get_session(), web.acting(), arrival_id)


@bp.post("/copies/<int:copy_id>/undo")
@spec.validate(resp=Response(HTTP_200=ItemOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["ingestion"],
               force_resp_serialize=True, operation_id="undoCopy")
def undo_copy(copy_id: int):
    """Take a placed copy back out of the library (a read-write key); its files go back where they arrived."""
    return arrivals_api.undo_copy(get_session(), web.acting(), copy_id)


@bp.delete("/copies/<int:copy_id>")
@spec.validate(query=RemoveQuery, resp=Response(HTTP_200=RecycledOut, HTTP_401=ProblemDetails,
                                                HTTP_403=ProblemDetails, HTTP_404=ProblemDetails,
                                                HTTP_409=ProblemDetails), tags=["recycle"],
               force_resp_serialize=True, operation_id="removeCopy")
def remove_copy(copy_id: int, query: RemoveQuery):
    """Move a held copy to the recycle area (a read-write key; an admin's, or the key of the member who brought it
    in). Its files are kept until the retention period ends and it can be restored until then. A media with no
    copy left is not held. It never re-wants the media unless `get_it_again` is true."""
    return recycle_api.remove(get_session(), web.acting(), copy_id, query.get_it_again)


@bp.post("/copies/<int:copy_id>/restore")
@spec.validate(resp=Response(HTTP_200=RecycledOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["recycle"],
               force_resp_serialize=True, operation_id="restoreCopy")
def restore_copy(copy_id: int):
    """Bring a recycled copy back (a read-write key). `copy_id` is the id the copy had when it was removed. It comes
    back as a new copy (see `restored_copy_id`) with the same files at the same paths. Refused, moving nothing, if a
    file changed or its place is taken."""
    return recycle_api.restore(get_session(), web.acting(), copy_id)


@bp.get("/recycle")
@spec.validate(query=PageParams, resp=Response(HTTP_200=RecycledPage, HTTP_400=ProblemDetails,
                                               HTTP_401=ProblemDetails), tags=["recycle"],
               force_resp_serialize=True, operation_id="listRecycled")
def list_recycled(query: PageParams):
    """The recycle area: every removed copy, newest first, with its files and what became of it."""
    return recycle_api.listing(get_session(), query)


@bp.get("/authors")
@spec.validate(query=AuthorQuery, resp=Response(HTTP_200=AuthorOut, HTTP_400=ProblemDetails,
                                                HTTP_401=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="getAuthor")
def get_author(query: AuthorQuery):
    """Everything the library has by one author, found by name. An author nobody credits is an empty list."""
    return media_api.author(get_session(), query.name)


@bp.get("/history")
@spec.validate(query=HistoryQuery, resp=Response(HTTP_200=HistoryPage, HTTP_400=ProblemDetails,
                                                 HTTP_401=ProblemDetails, HTTP_403=ProblemDetails),
               tags=["history"], force_resp_serialize=True, operation_id="getHistory")
def get_history(query: HistoryQuery):
    """Everything that happened, newest first, filtered by member, kind of event and date (an admin's key only)."""
    return history_api.listing(get_session(), web.acting(), query)


@bp.get("/truth-discovery/trust")
@spec.validate(resp=Response(HTTP_200=TrustList, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails),
               tags=["truth discovery"], force_resp_serialize=True, operation_id="getTrust")
def get_trust():
    """How far each source is trusted for each field: the nightly run's score, or the seed until one is computed."""
    return truth_api.trust_list(get_session(), web.acting())


@bp.post("/truth-discovery/run")
@spec.validate(resp=Response(HTTP_200=TruthRunOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails),
               tags=["truth discovery"], force_resp_serialize=True, operation_id="runTruthDiscovery")
def run_truth_discovery():
    """Recompute every source's trust and choose every media's fields again, now (an admin's read-write key)."""
    return truth_api.run_now(get_session(), web.acting())


@bp.get("/openapi.json")
@public
def openapi_document():
    """The OpenAPI document of this API. It is not in the document itself."""
    return current_app.json.response(spec.spec)


__all__ = ["bp"]
