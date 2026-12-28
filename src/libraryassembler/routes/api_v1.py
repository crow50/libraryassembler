"""The /api/v1 routes. Each parses the request, calls a service and renders; none holds logic."""
from __future__ import annotations

from flask import Blueprint, current_app, request
from spectree import Response

from .. import health, version
from ..api import me
from ..api import arrivals as arrivals_api
from ..api import finding as finding_api
from ..api import follows as follows_api
from ..api import history as history_api
from ..api import lookup as lookup_api
from ..api import media as media_api
from ..api import recycle as recycle_api
from ..api import retrieval as retrieval_api
from ..api import review as review_api
from ..api import series as series_api
from ..api import truth as truth_api
from ..api import wantlists as wantlists_api
from ..api.schemas import (ChooseIn, ConfirmOut, EntryQuery, RematchIn, WantEntryOut, WantEntryPage, WantListIn,
                           WantListOut, WantListPage,
                           BlocklistPage, BlockedOut, ConnectionsOut, GrabIn, GrabOut, GrabPage, RequestIn,
                           RequestOut, SearchOut, WantedOut, WantedPage, ArrivalOut, ArrivalPage, AuthorOut,
                           AuthorQuery, HealthResponse, HistoryPage,
                           HistoryQuery, ItemOut, LookupOut, LookupQuery, MediaIn, MediaListQuery, MediaOut,
                           MediaPage, MediaPatch, MergeIn, MeResponse, PageParams, ProblemDetails, RecycledOut,
                           RecycledPage,
                           RefreshIn, RefreshOut, RemoveQuery, SeriesLinkIn, SeriesLinkOut, SeriesOut, SeriesPage,
                           SeriesGetIn, SeriesGetOut, TrustList, TruthRunOut, WorksSearch, WorksSearchOut,
                           AcceptIn, AcceptOut, AuthorCandidatePage, AuthorCandidateQuery, SuggestionPage, BackfillDone,
                           BackfillOut, FollowEntryOut, FollowIn, FollowOut, FollowPage, FollowPatch, SyncOut,
                           DeleteOut, DeleteQuery, FailedIn, CoverChoiceIn, CoverChoicesOut, ReviewConfirmIn,
                           ReviewDetailOut, ReviewEnterIn, ReviewItemOut, ReviewLeaveIn, ReviewPage, ReviewPickIn,
                           ReviewQuery, SearchQuery)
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


@bp.get("/media/<int:media_id>/cover/choices")
@spec.validate(resp=Response(HTTP_200=CoverChoicesOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails),
               tags=["media"], force_resp_serialize=True, operation_id="getCoverChoices")
def get_cover_choices(media_id: int):
    """Which covers can be chosen for a media, and which one a member chose."""
    return media_api.cover_choices(get_session(), media_id)


@bp.post("/media/<int:media_id>/cover")
@spec.validate(json=CoverChoiceIn, resp=Response(HTTP_200=CoverChoicesOut, HTTP_401=ProblemDetails,
                                                 HTTP_403=ProblemDetails, HTTP_404=ProblemDetails,
                                                 HTTP_409=ProblemDetails),
               tags=["media"], force_resp_serialize=True, operation_id="chooseCover")
def choose_media_cover(media_id: int, json: CoverChoiceIn):
    """Choose the cover from the file itself or from Open Library (a read-write key). A revision: it shows in History
    and can be taken back with the revert of the field `cover`. Refused when there is none (`cover_not_available`)."""
    return media_api.choose_cover(get_session(), web.acting(), media_id, json.source)


@bp.put("/media/<int:media_id>/cover")
@spec.validate(resp=Response(HTTP_200=CoverChoicesOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                             HTTP_403=ProblemDetails, HTTP_404=ProblemDetails),
               tags=["media"], force_resp_serialize=True, operation_id="uploadCover")
def upload_media_cover(media_id: int):
    """Use a picture of your own as the cover (a read-write key): send the picture as the request body. It must be a
    JPEG, PNG or WebP picture of 5 MB at most (`cover_invalid`); it is chosen as the cover, as a revision."""
    return media_api.upload_cover(get_session(), web.acting(), media_id, request.get_data(cache=False))


@bp.get("/media/<int:media_id>/cover")
@spec.validate(resp=Response(HTTP_401=ProblemDetails, HTTP_404=ProblemDetails), tags=["media"],
               operation_id="getMediaCover")
def get_media_cover(media_id: int):
    """The cover picture (a JPEG) of a media. 404 when it has none; the library fetches it from Open Library once."""
    return media_api.cover(get_session(), media_id)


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


@bp.delete("/media/<int:media_id>")
@spec.validate(query=DeleteQuery, resp=Response(HTTP_200=DeleteOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                                HTTP_403=ProblemDetails, HTTP_404=ProblemDetails,
                                                HTTP_409=ProblemDetails),
               tags=["media"], force_resp_serialize=True, operation_id="deleteMedia")
def delete_media(media_id: int, query: DeleteQuery):
    """Delete a book or audiobook for good (an admin's read-write key): it leaves the library and the Wanted list, with
    its identifiers, series places, copies, recycled copies and grabs; History keeps that it happened. `delete_files`
    (off by default) also deletes the files the library holds for it from disk; `also_other_format` deletes the same
    work's other format in the same step. Refused, changing nothing: not an admin (`delete_admin_only`), merged
    (`media_merged`), another media merged into it (`delete_has_merged`), a copy moving (`delete_not_settled`)."""
    return media_api.delete(get_session(), web.acting(), media_id, query)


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


@bp.delete("/media/<int:media_id>/series/<int:series_id>")
@spec.validate(resp=Response(HTTP_200=MediaOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["series"], force_resp_serialize=True, operation_id="unlinkMediaFromSeries")
def unlink_media_from_series(media_id: int, series_id: int):
    """Take a media out of one series (a read-write key). The series stays; History keeps the old place."""
    return series_api.unlink(get_session(), web.acting(), media_id, series_id)


@bp.post("/media/<int:media_id>/series/revert")
@spec.validate(resp=Response(HTTP_200=MediaOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["series"], force_resp_serialize=True, operation_id="revertMediaSeries")
def revert_media_series(media_id: int):
    """Take a media's places in series back to what they were before the last change (a read-write key)."""
    return series_api.revert(get_session(), web.acting(), media_id)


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


@bp.get("/works")
@spec.validate(query=WorksSearch, resp=Response(HTTP_200=WorksSearchOut, HTTP_400=ProblemDetails,
                                                HTTP_401=ProblemDetails, HTTP_409=ProblemDetails,
                                                HTTP_503=ProblemDetails),
               tags=["metadata"], force_resp_serialize=True, operation_id="searchWorks")
def search_works(query: WorksSearch):
    """The Add page's search: a title, an author, a series, an ISBN or an ASIN. Works in a series come grouped under
    it in reading order, then works with no series, then collections; each says what the library has of it as an
    ebook and as an audiobook. Answers are cached."""
    return finding_api.search(get_session(), web.acting(), query.q, query.refresh)


@bp.post("/series/<series_key>/get")
@spec.validate(json=SeriesGetIn, resp=Response(HTTP_200=SeriesGetOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                               HTTP_403=ProblemDetails, HTTP_404=ProblemDetails,
                                               HTTP_409=ProblemDetails, HTTP_503=ProblemDetails),
               tags=["series"], force_resp_serialize=True, operation_id="getWholeSeries")
def get_whole_series(series_key: str, json: SeriesGetIn):
    """Want every book of a series (Open Library's key, such as OL334747L) as ebooks, audiobooks or both (a read-write
    key). Books already held or wanted are skipped. The library wants five a round, in reading order."""
    return finding_api.get_series(get_session(), web.acting(), series_key, json.formats)


_FOLLOW_ERRORS = dict(HTTP_400=ProblemDetails, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                      HTTP_404=ProblemDetails, HTTP_409=ProblemDetails, HTTP_503=ProblemDetails)


@bp.get("/follows")
@spec.validate(resp=Response(HTTP_200=FollowPage, HTTP_401=ProblemDetails), tags=["follows"],
               force_resp_serialize=True, operation_id="listFollows")
def list_follows():
    """Every follow that is not ended, with where it stands and how many suggestions wait."""
    return follows_api.listing(get_session())


@bp.get("/follows/authors")
@spec.validate(query=AuthorCandidateQuery, resp=Response(HTTP_200=AuthorCandidatePage, **_FOLLOW_ERRORS),
               tags=["follows"], force_resp_serialize=True, operation_id="findAuthorsToFollow")
def follow_authors(query: AuthorCandidateQuery):
    """The authors a provider knows by a name, for a follow to be made from one (several people share a name)."""
    return follows_api.candidates(get_session(), query.name)


@bp.get("/follows/suggestions")
@spec.validate(resp=Response(HTTP_200=SuggestionPage, HTTP_401=ProblemDetails), tags=["follows"],
               force_resp_serialize=True, operation_id="listSuggestions")
def list_suggestions():
    """Every suggestion waiting for an answer, of every follow."""
    return follows_api.suggestions(get_session())


@bp.post("/follows")
@spec.validate(json=FollowIn, resp=Response(HTTP_200=FollowOut, **_FOLLOW_ERRORS), tags=["follows"],
               force_resp_serialize=True, operation_id="createFollow")
def create_follow(json: FollowIn):
    """Follow a series or an author (a read-write key). The list the provider gives now is the back catalogue."""
    return follows_api.create(get_session(), web.acting(), json)


@bp.get("/follows/<int:follow_id>")
@spec.validate(resp=Response(HTTP_200=FollowOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails), tags=["follows"],
               force_resp_serialize=True, operation_id="getFollow")
def get_follow(follow_id: int):
    """One follow with its entries and what became of each."""
    return follows_api.one(get_session(), follow_id)


@bp.patch("/follows/<int:follow_id>")
@spec.validate(json=FollowPatch, resp=Response(HTTP_200=FollowOut, **_FOLLOW_ERRORS), tags=["follows"],
               force_resp_serialize=True, operation_id="updateFollow")
def update_follow(follow_id: int, json: FollowPatch):
    """Change a follow's mode or formats (a read-write key)."""
    return follows_api.patch(get_session(), web.acting(), follow_id, json)


@bp.post("/follows/<int:follow_id>/sync")
@spec.validate(resp=Response(HTTP_200=SyncOut, **_FOLLOW_ERRORS), tags=["follows"], force_resp_serialize=True,
               operation_id="syncFollow")
def sync_follow(follow_id: int):
    """Check now (a read-write key). A provider that is down is answered with `ok: false` and changes nothing."""
    return follows_api.sync(get_session(), web.acting(), follow_id)


@bp.post("/follows/<int:follow_id>/pause")
@spec.validate(resp=Response(HTTP_200=FollowOut, **_FOLLOW_ERRORS), tags=["follows"], force_resp_serialize=True,
               operation_id="pauseFollow")
def pause_follow(follow_id: int):
    """Pause a follow (a read-write key): nothing is checked or wanted until it is resumed."""
    return follows_api.pause(get_session(), web.acting(), follow_id, True)


@bp.post("/follows/<int:follow_id>/resume")
@spec.validate(resp=Response(HTTP_200=FollowOut, **_FOLLOW_ERRORS), tags=["follows"], force_resp_serialize=True,
               operation_id="resumeFollow")
def resume_follow(follow_id: int):
    """Resume a paused follow (a read-write key)."""
    return follows_api.pause(get_session(), web.acting(), follow_id, False)


@bp.post("/follows/<int:follow_id>/unfollow")
@spec.validate(resp=Response(HTTP_200=FollowOut, **_FOLLOW_ERRORS), tags=["follows"], force_resp_serialize=True,
               operation_id="unfollow")
def unfollow(follow_id: int):
    """End a follow (a read-write key). What it wanted stays wanted; the record stays."""
    return follows_api.unfollow(get_session(), web.acting(), follow_id)


@bp.get("/follows/<int:follow_id>/backfill")
@spec.validate(resp=Response(HTTP_200=BackfillOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails,
                             HTTP_409=ProblemDetails), tags=["follows"], force_resp_serialize=True,
               operation_id="previewBackfill")
def preview_backfill(follow_id: int):
    """What a backfill would want in each format: the back catalogue not yet held or wanted. Wants nothing."""
    return follows_api.backfill_plan(get_session(), follow_id)


@bp.post("/follows/<int:follow_id>/backfill")
@spec.validate(resp=Response(HTTP_200=BackfillDone, **_FOLLOW_ERRORS), tags=["follows"], force_resp_serialize=True,
               operation_id="backfill")
def backfill_follow(follow_id: int):
    """Want the back catalogue (a read-write key): one want list per format, wanted five a round in reading order."""
    return follows_api.backfill(get_session(), web.acting(), follow_id)


@bp.post("/follows/entries/<int:entry_id>/accept")
@spec.validate(json=AcceptIn, resp=Response(HTTP_200=AcceptOut, **_FOLLOW_ERRORS), tags=["follows"],
               force_resp_serialize=True, operation_id="acceptSuggestion")
def accept_suggestion(entry_id: int, json: AcceptIn):
    """Get a suggested entry in the formats chosen (a read-write key)."""
    return follows_api.accept(get_session(), web.acting(), entry_id, json.formats)


@bp.post("/follows/entries/<int:entry_id>/dismiss")
@spec.validate(resp=Response(HTTP_200=FollowEntryOut, **_FOLLOW_ERRORS), tags=["follows"],
               force_resp_serialize=True, operation_id="dismissSuggestion")
def dismiss_suggestion(entry_id: int):
    """Dismiss a suggestion (a read-write key): this follow does not suggest it again."""
    return follows_api.dismiss(get_session(), web.acting(), entry_id)


@bp.post("/media/<int:media_id>/refresh")
@spec.validate(json=RefreshIn, resp=Response(HTTP_200=RefreshOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                             HTTP_403=ProblemDetails, HTTP_404=ProblemDetails,
                                             HTTP_409=ProblemDetails, HTTP_503=ProblemDetails),
               tags=["metadata"], force_resp_serialize=True, operation_id="refreshMedia")
def refresh_media(media_id: int, json: RefreshIn):
    """Check a media against what a service says about its ISBN (a read-write key). A field a member set is kept."""
    return lookup_api.refresh(get_session(), web.acting(), media_id, json)


_REVIEW = dict(HTTP_401=ProblemDetails, HTTP_403=ProblemDetails, HTTP_404=ProblemDetails, HTTP_409=ProblemDetails)


@bp.get("/review")
@spec.validate(query=PageParams, resp=Response(HTTP_200=ReviewPage, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails),
               tags=["review"], force_resp_serialize=True, operation_id="listReview")
def list_review(query: PageParams):
    """The items waiting for a decision, oldest first, each with why it waits and what its files say."""
    return review_api.listing(get_session(), query)


@bp.get("/review/<int:item_id>")
@spec.validate(query=ReviewQuery, resp=Response(HTTP_200=ReviewDetailOut, HTTP_401=ProblemDetails,
                                                HTTP_404=ProblemDetails),
               tags=["review"], force_resp_serialize=True, operation_id="getReviewItem")
def get_review_item(item_id: int, query: ReviewQuery):
    """One item with its evidence and up to three candidates, each cell judged against the file. None is preselected.
    `q` asks the services about that text instead. A service that is down is a `note`, not an error."""
    return review_api.one(get_session(), web.acting(), item_id, query.q)


@bp.post("/review/<int:item_id>/confirm")
@spec.validate(json=ReviewConfirmIn, resp=Response(HTTP_200=ReviewItemOut, HTTP_400=ProblemDetails, **_REVIEW),
               tags=["review"], force_resp_serialize=True, operation_id="confirmReviewCandidate")
def confirm_review_item(item_id: int, json: ReviewConfirmIn):
    """Confirm one candidate by its `token` (a read-write key). It is filed as any identified item is. A stale item
    is refused (`review_item_resolved`) and nothing changes."""
    return review_api.confirm(get_session(), web.acting(), item_id, json.token)


@bp.post("/review/<int:item_id>/pick")
@spec.validate(json=ReviewPickIn, resp=Response(HTTP_200=ReviewItemOut, HTTP_400=ProblemDetails, **_REVIEW),
               tags=["review"], force_resp_serialize=True, operation_id="pickReviewMedia")
def pick_review_item(item_id: int, json: ReviewPickIn):
    """File the item under a book the library already has (a read-write key); `review_wrong_kind` if it is the other
    kind."""
    return review_api.pick(get_session(), web.acting(), item_id, json.media_id)


@bp.post("/review/<int:item_id>/replace")
@spec.validate(resp=Response(HTTP_200=ReviewItemOut, **_REVIEW), tags=["review"], force_resp_serialize=True,
               operation_id="replaceHeldCopy")
def replace_held_copy(item_id: int):
    """For an item that matched a book the library already holds (`review_held_media`): file it as that book and, once
    it is organized, move the held copies to the recycle area (a read-write key; only a member who may remove them)."""
    return review_api.replace(get_session(), web.acting(), item_id)


@bp.post("/review/<int:item_id>/enter")
@spec.validate(json=ReviewEnterIn, resp=Response(HTTP_200=ReviewItemOut, HTTP_400=ProblemDetails, **_REVIEW),
               tags=["review"], force_resp_serialize=True, operation_id="enterReviewItem")
def enter_review_item(item_id: int, json: ReviewEnterIn):
    """File the item as a book entered by hand (a read-write key): found in the library if it is there, else made."""
    return review_api.enter(get_session(), web.acting(), item_id, json)


@bp.post("/review/<int:item_id>/leave")
@spec.validate(json=ReviewLeaveIn, resp=Response(HTTP_200=ReviewItemOut, HTTP_400=ProblemDetails, **_REVIEW),
               tags=["review"], force_resp_serialize=True, operation_id="leaveReviewItem")
def leave_review_item(item_id: int, json: ReviewLeaveIn):
    """Leave the item unidentified (a read-write key): it stays in staging and leaves the queue. With
    `block_release`, a download that was the wrong book is blocklisted and the next release searched for."""
    return review_api.leave(get_session(), web.acting(), item_id, json)


@bp.post("/review/<int:item_id>/undo")
@spec.validate(resp=Response(HTTP_200=ReviewItemOut, **_REVIEW), tags=["review"], force_resp_serialize=True,
               operation_id="undoReviewDecision")
def undo_review_decision(item_id: int):
    """Take a decision back (a read-write key): a placed copy leaves the library as any placement is taken back, and
    an item left unidentified returns to review."""
    return review_api.undo(get_session(), web.acting(), item_id)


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
    copy left is not held. It never re-wants the media unless `get_it_again` is true. `block_release` also blocklists
    the release the copy came from."""
    return recycle_api.remove(get_session(), web.acting(), copy_id, query.get_it_again, query.block_release)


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


# --- retrieval (slice 8) -----------------------------------------------------------------------------------------


@bp.post("/requests")
@spec.validate(json=RequestIn, resp=Response(HTTP_200=RequestOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                             HTTP_403=ProblemDetails, HTTP_409=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="requestMedia")
def request_media(json: RequestIn):
    """Ask for a book or audiobook (a read-write key): the media an ISBN or ASIN already names, or a new one, marked
    wanted so the library searches for it. `result` says what happened; a media that is held is never re-wanted."""
    return retrieval_api.request(get_session(), web.acting(), json)


@bp.get("/wanted")
@spec.validate(query=PageParams, resp=Response(HTTP_200=WantedPage, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails),
               tags=["retrieval"], force_resp_serialize=True, operation_id="listWanted")
def list_wanted(query: PageParams):
    """What the household wants, each with where it stands: searching, downloading, waiting, needs attention."""
    return retrieval_api.wanted_list(get_session(), query)


@bp.post("/media/<int:media_id>/want")
@spec.validate(resp=Response(HTTP_200=WantedOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="wantMedia")
def want_media(media_id: int):
    """Mark a media wanted (a read-write key). Nothing is fetched at once: the next search round does it."""
    return retrieval_api.want(get_session(), web.acting(), media_id, True)


@bp.post("/media/<int:media_id>/unwant")
@spec.validate(resp=Response(HTTP_200=WantedOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="unwantMedia")
def unwant_media(media_id: int):
    """Stop wanting a media (a read-write key). Searches stop; a download already in progress is still taken in."""
    return retrieval_api.want(get_session(), web.acting(), media_id, False)


@bp.post("/media/<int:media_id>/search")
@spec.validate(query=SearchQuery, resp=Response(HTTP_200=SearchOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                                                HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["retrieval"], force_resp_serialize=True, operation_id="searchReleases")
def search_releases(media_id: int, query: SearchQuery):
    """Interactive search (a read-write key): ask every indexer that is offered to a person's search and judge every
    candidate. Accepted ones come first, best first; a rejected one carries the reason. Slow: it waits for the
    indexers. With `replace_copy_id` the search is for a better copy of that held one: only a release in a higher-ranked
    format is accepted (`release_not_an_upgrade` otherwise), and `upgrade` marks the ones that are."""
    return retrieval_api.search(get_session(), web.acting(), media_id, query.replace_copy_id)


@bp.post("/media/<int:media_id>/grabs")
@spec.validate(json=GrabIn, resp=Response(HTTP_200=GrabOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                          HTTP_403=ProblemDetails, HTTP_404=ProblemDetails, HTTP_409=ProblemDetails),
               tags=["retrieval"], force_resp_serialize=True, operation_id="grabRelease")
def grab_release(media_id: int, json: GrabIn):
    """Grab a release from a search (a read-write key). One the library rejected is refused with its reason (409)
    unless `force` is true, which overrides the rules and is recorded as the member's choice."""
    return retrieval_api.pick(get_session(), web.acting(), media_id, json)


@bp.get("/grabs")
@spec.validate(query=PageParams, resp=Response(HTTP_200=GrabPage, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails),
               tags=["retrieval"], force_resp_serialize=True, operation_id="listGrabs")
def list_grabs(query: PageParams):
    """Every attempt to get a release, newest first, with where it stands and why it failed or waits."""
    return retrieval_api.grab_list(get_session(), query)


@bp.get("/grabs/<int:grab_id>")
@spec.validate(resp=Response(HTTP_200=GrabOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="getGrab")
def get_grab(grab_id: int):
    """One grab."""
    return retrieval_api.grab_one(get_session(), grab_id)


@bp.post("/grabs/<int:grab_id>/fail")
@spec.validate(json=FailedIn, resp=Response(HTTP_200=GrabOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                                            HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="markGrabFailed")
def mark_grab_failed(grab_id: int, json: FailedIn):
    """Say a download is bad (a read-write key): the job is removed from the client (with its data unless it was
    already filed), the release is blocklisted with a note and counts toward the retry cap, and the media is searched
    again at once, skipping that release. Refused for a grab that is already failed or cancelled."""
    return retrieval_api.mark_failed(get_session(), web.acting(), grab_id, json.note)


@bp.post("/grabs/<int:grab_id>/cancel")
@spec.validate(resp=Response(HTTP_200=GrabOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="cancelGrab")
def cancel_grab(grab_id: int):
    """Stop a grab (a read-write key): the job leaves the client; nothing is blocklisted or counted."""
    return retrieval_api.cancel(get_session(), web.acting(), grab_id)


@bp.get("/blocklist")
@spec.validate(query=PageParams, resp=Response(HTTP_200=BlocklistPage, HTTP_400=ProblemDetails,
                                               HTTP_401=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="listBlocklist")
def list_blocklist(query: PageParams):
    """Releases that will not be picked again, newest first; a removed block stays, marked removed."""
    return retrieval_api.blocklist(get_session(), query)


@bp.delete("/blocklist/<int:entry_id>")
@spec.validate(resp=Response(HTTP_200=BlockedOut, HTTP_401=ProblemDetails, HTTP_403=ProblemDetails,
                             HTTP_404=ProblemDetails, HTTP_409=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="removeBlock")
def remove_block(entry_id: int):
    """Take a release off the blocklist (a read-write key). The record is kept."""
    return retrieval_api.unblock(get_session(), web.acting(), entry_id)


@bp.get("/health/connections")
@spec.validate(resp=Response(HTTP_200=ConnectionsOut, HTTP_401=ProblemDetails), tags=["retrieval"],
               force_resp_serialize=True, operation_id="getConnectionsHealth")
def get_connections_health():
    """Every indexer, download client, Prowlarr and metadata provider with its state and the reason it is not well.
    No key or password is ever in it."""
    return retrieval_api.connections_health(get_session())


# --- want lists (slice 9) ------------------------------------------------------------------------------------

_LIST = dict(HTTP_401=ProblemDetails, HTTP_403=ProblemDetails, HTTP_404=ProblemDetails, HTTP_409=ProblemDetails)


@bp.post("/wantlists")
@spec.validate(json=WantListIn, resp=Response(HTTP_202=WantListOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                              HTTP_403=ProblemDetails), tags=["wantlists"],
               force_resp_serialize=True, operation_id="createWantList")
def create_want_list(json: WantListIn):
    """Make a want list from pasted lines (`text`) or a CSV (`csv`, with `roles` for its columns; guessed from the
    headers when left out). Answers accepted: the library reads and matches it a few entries a round, so poll
    `GET /wantlists/{id}` (`looked_at` of `total`, `state` goes from matching to review). Nothing is wanted until
    `confirm`. Needs a read-write key."""
    return wantlists_api.create(get_session(), web.acting(), json), 202


@bp.get("/wantlists")
@spec.validate(query=PageParams, resp=Response(HTTP_200=WantListPage, HTTP_400=ProblemDetails,
                                               HTTP_401=ProblemDetails), tags=["wantlists"],
               force_resp_serialize=True, operation_id="listWantLists")
def list_want_lists(query: PageParams):
    """Every want list, newest first, with its bucket counts and how far it has got."""
    return wantlists_api.listing(get_session(), query)


@bp.get("/wantlists/<int:list_id>")
@spec.validate(resp=Response(HTTP_200=WantListOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails),
               tags=["wantlists"], force_resp_serialize=True, operation_id="getWantList")
def get_want_list(list_id: int):
    """One want list with its counts: `pending` is what has not been looked at yet."""
    return wantlists_api.one(get_session(), list_id)


@bp.get("/wantlists/<int:list_id>/entries")
@spec.validate(query=EntryQuery, resp=Response(HTTP_200=WantEntryPage, HTTP_400=ProblemDetails,
                                               HTTP_401=ProblemDetails, HTTP_404=ProblemDetails),
               tags=["wantlists"], force_resp_serialize=True, operation_id="listWantListEntries")
def list_want_entries(list_id: int, query: EntryQuery):
    """A list's entries in list order, optionally only one bucket (matched, held, wanted, ambiguous, unmatched,
    unverifiable, unparseable, pending), each with what was read, what was found and why."""
    return wantlists_api.entries(get_session(), list_id, query)


@bp.post("/wantlists/<int:list_id>/confirm")
@spec.validate(resp=Response(HTTP_200=ConfirmOut, **_LIST), tags=["wantlists"], force_resp_serialize=True,
               operation_id="confirmWantList")
def confirm_want_list(list_id: int):
    """Confirm (a read-write key): the entries that are matched now are queued and wanted a few at a time, in list
    order. Refused while entries are still being matched (`wantlist_still_matching`) or none is matched."""
    return wantlists_api.confirm(get_session(), web.acting(), list_id)


@bp.post("/wantlists/<int:list_id>/discard")
@spec.validate(resp=Response(HTTP_200=WantListOut, **_LIST), tags=["wantlists"], force_resp_serialize=True,
               operation_id="discardWantList")
def discard_want_list(list_id: int):
    """Throw the whole list away (a read-write key). What was already wanted stays wanted."""
    return wantlists_api.discard_list(get_session(), web.acting(), list_id)


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/choose")
@spec.validate(json=ChooseIn, resp=Response(HTTP_200=WantEntryOut, HTTP_400=ProblemDetails, **_LIST),
               tags=["wantlists"], force_resp_serialize=True, operation_id="chooseWantEntry")
def choose_want_entry(list_id: int, entry_id: int, json: ChooseIn):
    """Take one of an ambiguous or unmatched entry's candidates (a read-write key); it joins the next confirm."""
    return wantlists_api.choose(get_session(), web.acting(), list_id, entry_id, json.index)


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/add-anyway")
@spec.validate(resp=Response(HTTP_200=WantEntryOut, HTTP_400=ProblemDetails, **_LIST), tags=["wantlists"],
               force_resp_serialize=True, operation_id="addWantEntryAnyway")
def add_want_entry_anyway(list_id: int, entry_id: int):
    """Make an unverified media from the entry and want it now (a read-write key). It always works."""
    return wantlists_api.add_anyway(get_session(), web.acting(), list_id, entry_id)


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/discard")
@spec.validate(resp=Response(HTTP_200=WantEntryOut, **_LIST), tags=["wantlists"], force_resp_serialize=True,
               operation_id="discardWantEntry")
def discard_want_entry(list_id: int, entry_id: int):
    """Leave one entry out (a read-write key)."""
    return wantlists_api.discard(get_session(), web.acting(), list_id, entry_id)


@bp.post("/wantlists/<int:list_id>/entries/<int:entry_id>/rematch")
@spec.validate(json=RematchIn, resp=Response(HTTP_200=WantEntryOut, **_LIST), tags=["wantlists"],
               force_resp_serialize=True, operation_id="rematchWantEntry")
def rematch_want_entry(list_id: int, entry_id: int, json: RematchIn):
    """Read an entry again from a corrected line and match it again (a read-write key)."""
    return wantlists_api.rematch(get_session(), web.acting(), list_id, entry_id, json.text)


__all__ = ["bp"]
