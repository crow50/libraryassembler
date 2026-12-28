"""The Pydantic models the API's routes use. They define the OpenAPI document, and later the MCP tools' inputs."""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class HealthResponse(BaseModel):
    status: str = Field(description="ok when the library answers and its database does")
    version: str = Field(description="The running version: the commit's date and short id, or unknown")


class ProblemDetails(BaseModel):
    """A refusal or an error, as RFC 9457 problem details (``application/problem+json``).

    A refusal also carries the reason code from the closed list (``reasons.py``) and the details it declares.
    """

    type: str = Field(description="urn:libraryassembler:reason:<code> for a refusal, else about:blank")
    title: str = Field(description="The HTTP status phrase")
    status: int
    detail: str = Field(description="A sentence for a person, built from the reason and its details")
    reason: str | None = Field(default=None, description="The reason code, for a refusal")
    details: dict[str, Any] | None = Field(default=None, description="The details the reason declares")
    errors: list[dict[str, Any]] | None = Field(default=None, description="What was wrong with the request")


class PageParams(BaseModel):
    """The query every list takes: how many items, and where to carry on from."""

    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Items per page, 1 to 200")
    cursor: str | None = Field(default=None, description="The next_cursor of the previous page; opaque")


Item = TypeVar("Item")


class Page(BaseModel, Generic[Item]):
    items: list[Item]
    next_cursor: str | None = Field(default=None, description="Pass as cursor for the next page; null on the last")


class MemberOut(BaseModel):
    name: str
    role: str = Field(description="admin or member; the role the key acts with, as it is now")


class KeyOut(BaseModel):
    key_id: str = Field(description="The 8 characters after la_, which identify the key. Never the key itself")
    label: str
    scope: str = Field(description="read_only or read_write")
    expires_at: str | None = Field(default=None, description="When the key stops working, UTC; null for never")


class MeResponse(BaseModel):
    """Who the call is made as: the member and the key."""

    member: MemberOut
    key: KeyOut


class IdentifierIn(BaseModel):
    scheme: str = Field(description="isbn, asin, openlibrary or hardcover")
    value: str = Field(description="As the person has it; the library keeps it in one normal form")


class IdentifierOut(BaseModel):
    scheme: str
    value: str = Field(description="In the scheme's normal form (an ISBN is always an ISBN-13 without hyphens)")


class CopyOut(BaseModel):
    id: int
    format: str
    state: str


class MediaSeriesOut(BaseModel):
    series_id: int
    name: str
    position: float | None = Field(description="Where it stands in the series; null when not known")
    position_end: float | None = Field(description="The last place an omnibus covers; null for one book")
    primary: bool = Field(description="The series that names this media; one at most")


class MediaIn(BaseModel):
    """What a media is made with. Only the kind and title are required."""

    kind: str = Field(description="book or audiobook")
    title: str
    authors: list[str] = Field(default_factory=list, description="Author names, in order")
    description: str | None = None
    identifiers: list[IdentifierIn] = Field(default_factory=list)
    wanted: bool = Field(default=False, description="The household wants a copy; this starts nothing by itself")


class FailedIn(BaseModel):
    note: str | None = Field(default=None, description="Why it is bad; kept on the blocklist entry")


class MergeIn(BaseModel):
    """The media to keep: the one in the path is merged into it."""

    into: int = Field(description="The id of the media that survives; it must be of the same kind")


class DeleteQuery(BaseModel):
    delete_files: bool = Field(default=False, description="Also delete the files the library holds for it from disk. "
                               "Off by default: the library forgets the copies and the files stay where they are")
    also_other_format: bool = Field(default=False, description="Also delete the same work's other format (an ebook's "
                                    "audiobook, an audiobook's ebook)")


class DeletedOut(BaseModel):
    id: int
    title: str
    kind: str
    copies: int = Field(description="Copies the library held, now forgotten")
    files_deleted: int = Field(description="Files deleted from disk (0 unless delete_files was asked for)")
    files_kept: int = Field(description="Files the library knew of that stay on disk")


class DeleteOut(BaseModel):
    deleted: list[DeletedOut]


class CoverChoiceIn(BaseModel):
    source: str = Field(description="embedded (the cover in the file) or provider (Open Library's)")


class CoverChoicesOut(BaseModel):
    chosen: str | None = Field(description="What a member chose: embedded, provider, upload:<id>; null if nobody did")
    embedded: bool = Field(description="The media's files have a cover")
    provider: bool = Field(description="Open Library can be asked for one (an ISBN and the provider is on)")
    upload: bool = Field(description="A picture of a member's own is kept")


class ReviewItemOut(BaseModel):
    id: int
    arrival_id: int
    label: str = Field(description="What the file or folder is called")
    kind: str
    format: str
    state: str = Field(description="in_review while it waits; identified, organized, unidentified... after a decision")
    reason_code: str | None
    reason: str | None = Field(description="Why it waits, in a sentence")
    media_id: int | None
    files: list[str]
    evidence: dict | None = Field(description="What the files say about themselves")


class ReviewPage(Page[ReviewItemOut]):
    """One page of the items waiting in review, oldest first."""


class ReviewCellOut(BaseModel):
    field: str
    label: str
    file: str | None = Field(description="What the file says; null when it says nothing")
    candidate: str | None = Field(description="What this record says; null when it says nothing")
    judged: str = Field(description="agrees, differs, or silent (the file says nothing to judge against)")


class ReviewCandidateOut(BaseModel):
    token: str = Field(description="Pass to confirm to choose this record")
    provider: str
    title: str
    authors: list[str]
    matches: int = Field(description="How many of the fields the file speaks to this record agrees with")
    total: int = Field(description="How many fields the file speaks to")
    warning: str | None = Field(description="Set when the record looks like the wrong kind")
    cells: list[ReviewCellOut]


class ReviewDetailOut(BaseModel):
    item: ReviewItemOut
    open: bool = Field(description="Still waiting for a decision")
    note: str | None = Field(description="Why there are no candidates, or fewer: a service is down or has none")
    grab_id: int | None = Field(description="The download it came from; leaving it unidentified may block its release")
    file: list[dict] = Field(description="The file's claims, as field and value")
    candidates: list[ReviewCandidateOut] = Field(description="Up to three; none is preselected")


class ReviewConfirmIn(BaseModel):
    token: str


class ReviewPickIn(BaseModel):
    media_id: int = Field(description="A book the library has, of the same kind as the item")


class ReviewEnterIn(BaseModel):
    title: str
    authors: list[str] = Field(default_factory=list)


class ReviewLeaveIn(BaseModel):
    block_release: bool = Field(default=False, description="For a download that was the wrong book: block its "
                                "release and search for the next one")


class ReviewQuery(BaseModel):
    q: str | None = Field(default=None, description="Search the services for this text instead of asking about "
                          "what the file says")


class MediaPatch(BaseModel):
    """The fields to change; a field left out is left alone, and a description of null clears it."""

    title: str | None = None
    authors: list[str] | None = None
    description: str | None = None
    wanted: bool | None = None
    narrators: list[str] | None = None
    publisher: str | None = None
    year: int | None = None
    language: str | None = None


class MediaListQuery(PageParams):
    kind: str | None = Field(default=None, description="Only this kind: book or audiobook")


class AlternativeOut(BaseModel):
    value: Any = Field(description="What the sources said: text, a list of names or a number")
    sources: list[str]


class ChosenOut(BaseModel):
    """What truth discovery decided for one field of a media, and why (ADR 0008)."""

    field: str = Field(description="title, authors, description, narrators, publisher, year or runtime_seconds")
    value: Any = Field(description="The chosen value now in force; null when only a waiting value exists")
    sources: list[str] = Field(description="The sources that supported it")
    supported_by: list[str] = Field(description="The records it was read from: provider_record:<id> or item:<id>")
    disputed: bool = Field(description="A close contest: the runner-up is in runner_up")
    runner_up: AlternativeOut | None
    waiting: AlternativeOut | None = Field(description="A winner not applied because the copies are filed under the "
                                                       "current title or authors")


class MediaOut(BaseModel):
    id: int
    kind: str
    title: str
    authors: list[str]
    description: str | None
    wanted: bool
    narrators: list[str] | None = Field(default=None, description="Only in the answer for one media; null in lists")
    publisher: str | None = Field(default=None, description="Only in the answer for one media; null in lists")
    year: int | None = Field(default=None, description="Year first published; only in the answer for one media")
    language: str | None = Field(default=None, description="Only in the answer for one media; null in lists")
    unverified: bool = Field(description="No metadata provider has confirmed the title and authors yet")
    held: bool = Field(description="At least one copy is held")
    identifiers: list[IdentifierOut]
    copies: list[CopyOut]
    series: list[MediaSeriesOut]
    chosen: list[ChosenOut] | None = Field(default=None, description="What truth discovery chose for the media's "
                                           "fields, with its support; only in the answer for one media, null in lists")
    work: str | None = Field(default=None, description="The provider work it is a form of, such as "
                             "openlibrary:OL27448W; an ebook and an audiobook of one work share it")
    same_work: list[int] | None = Field(default=None, description="The ids of the other media made from the same work; "
                                        "only in the answer for one media, null in lists")
    merged_into: int | None = Field(default=None, description="Set when this media was merged into another: that "
                                    "media's id. A merged media keeps its record but has no copies or identifiers, "
                                    "and is not in the library's lists")


class MediaPage(Page[MediaOut]):
    """One page of media."""


class SeriesEntryOut(BaseModel):
    media_id: int
    title: str
    kind: str
    position: float | None
    position_end: float | None
    primary: bool


class SeriesOut(BaseModel):
    id: int
    name: str
    hardcover_id: str | None = Field(description="The series' id at Hardcover, when known")
    audnexus_asin: str | None = Field(description="The series' ASIN at Audnexus, when known")
    entries: list[SeriesEntryOut] = Field(description="In reading order; those with no place last")


class SeriesPage(Page[SeriesOut]):
    """One page of series."""


class SeriesLinkIn(BaseModel):
    """Put a media in a series. The library finds the series by its rule, or makes one; it never merges."""

    name: str
    hardcover_id: str | None = Field(default=None, description="Names the series first, before the name does")
    audnexus_asin: str | None = None
    position: float | None = Field(default=None, description="Optional decimal, such as 1 or 1.5")
    position_end: float | None = Field(default=None, description="The last place, for an omnibus")
    primary: bool = Field(default=False, description="Make this the media's primary series (the first is by default)")


class SeriesLinkOut(BaseModel):
    series: SeriesOut
    matched_by: str = Field(description="provider_id, name_and_author or new")


class LookupQuery(BaseModel):
    """What to look up: an ISBN, an ASIN, or a title, an author or both."""

    isbn: str | None = Field(default=None, description="An ISBN-10 or ISBN-13")
    asin: str | None = Field(default=None, description="An audiobook's ASIN, answered by Audnexus")
    title: str | None = None
    authors: str | None = Field(default=None, description="Author names, separated by semicolons")
    refresh: bool = Field(default=False, description="Ask the service again instead of using the cached answer")


class RecordOut(BaseModel):
    provider: str
    title: str
    authors: list[str]
    description: str | None
    identifiers: list[IdentifierOut]
    year: int | None
    publisher: str | None
    narrators: list[str]
    runtime_seconds: int | None
    series: str | None
    series_position: float | None


class LookupOut(BaseModel):
    records: list[RecordOut]
    from_cache: bool = Field(description="True when no service was asked: the answer was kept from before")


class RefreshIn(BaseModel):
    refresh: bool = Field(default=False, description="Ask the service again instead of using the cached answer")


class RefreshOut(BaseModel):
    media: MediaOut
    found: bool = Field(description="A service knows the ISBN")
    provider: str | None
    applied: list[str] = Field(description="Fields the service filled in")
    kept: list[str] = Field(description="Fields left alone because a member set them")
    unchanged: list[str] = Field(description="Fields that already said the same")
    waiting: list[str] = Field(default_factory=list, description="Fields whose chosen value waits, because the copies "
                               "are already filed under the old title or author (ADR 0008)")
    from_cache: bool
    summary: str = Field(description="What happened, as a sentence")


class ItemFileOut(BaseModel):
    path: str = Field(description="Relative to the arrival's folder")
    role: str = Field(description="part, extra or evidence")
    size: int
    sha256: str


class ItemOut(BaseModel):
    id: int
    state: str = Field(description="queued, identified, in_review, unidentified, organizing, organized, removed "
                       "or failed")
    label: str
    kind: str
    format: str
    reason_code: str | None = Field(description="Why it waits or failed: a code from the closed list")
    reason: str | None = Field(description="That reason as a sentence")
    media_id: int | None
    copy_id: int | None
    files: list[ItemFileOut]


class ArrivalOut(BaseModel):
    id: int
    kind: str
    source: str
    created_at: str
    complete: bool = Field(description="Every item is organized, in review or failed")
    items: list[ItemOut]


class ArrivalPage(Page[ArrivalOut]):
    """One page of arrivals, newest first."""


class RecycledFileOut(BaseModel):
    role: str = Field(description="part, extra (carried with the parts) or sidecar (written by the library)")
    path: str = Field(description="Relative to the copy's folder, with / between parts")
    size: int
    sha256: str = Field(description="What the file was when it was removed; a restore refuses a file that differs")


class RecycledOut(BaseModel):
    id: int = Field(description="The recycle record's id")
    copy_id: int = Field(description="The id the copy had. A restored copy gets a new one (restored_copy_id)")
    media_id: int
    kind: str
    format: str
    state: str = Field(description="removing, recycled, restoring, restored, purged or failed")
    folder: str | None = Field(description="Where the copy was, relative to its root")
    removed_at: str
    goes_at: str | None = Field(description="When retention deletes the files; null when kept or already gone")
    restored_copy_id: int | None
    reason_code: str | None = Field(description="Why it is failed: a code from the closed list")
    reason: str | None = Field(description="That reason as a sentence")
    files: list[RecycledFileOut]


class RecycledPage(Page[RecycledOut]):
    """One page of the recycle area's records, newest first."""


class RemoveQuery(BaseModel):
    get_it_again: bool = Field(default=False, description="Also put the media on the wanted list (default no)")
    block_release: bool = Field(default=False, description="Also blocklist the release the copy came from, when it "
                                "came from a download (default no; the page ticks it)")


class AuthorQuery(BaseModel):
    name: str = Field(description="The author's name; case, punctuation and spacing do not matter")


class AuthorOut(BaseModel):
    name: str = Field(description="The name as most of the works spell it")
    media: list[MediaOut] = Field(description="Every media that credits the author, books first")


class HistoryQuery(PageParams):
    """Filters for the log of everything that happened (admin keys only). ``media`` shows one media's history."""

    member: int | None = Field(default=None, description="Only what this member answers for, their keys included")
    kind: str | None = Field(default=None, description="Only this kind of event, such as media_added or move")
    since: str | None = Field(default=None, description="From this date, inclusive, YYYY-MM-DD")
    until: str | None = Field(default=None, description="To this date, inclusive, YYYY-MM-DD")
    media: int | None = Field(default=None, description="That media's own history instead of the whole log")


class PersonOut(BaseModel):
    kind: str = Field(description="member, library, service or api_key")
    name: str
    reference: str


class HistoryItemOut(BaseModel):
    id: int
    kind: str
    started_at: str
    ended_at: str | None
    outcome: str
    through: str = Field(description="web, api, mcp, cli or background")
    by: str = Field(description='Who answers for it: "Sam" or "Sam, through key agent-laptop"')
    responsible: PersonOut | None
    key: PersonOut | None
    services: list[PersonOut]
    reason_code: str | None
    reason: str | None


class HistoryPage(Page[HistoryItemOut]):
    """One page of the log, newest first."""


class TrustOut(BaseModel):
    """How far one source is believed for one field (ADR 0008)."""

    source: str = Field(description="A metadata provider, Embedded file metadata or Calibre record")
    field: str = Field(description="title, authors, narrators, publisher, year or runtime_seconds")
    trust: float = Field(description="Between 0 and 1: the nightly run's score, or the seed until one was computed")
    seed: float = Field(description="The starting value from the spec")
    claims: int = Field(description="How many facts the score rests on; 0 while it is still the seed")
    computed_at: str | None = Field(description="When the run that computed it recorded it; null while it is the seed")


class TrustList(BaseModel):
    items: list[TrustOut]


class TruthRunOut(BaseModel):
    """What a truth discovery run covered."""

    scores: int = Field(description="Source and field pairs whose trust was recomputed")
    media: int = Field(description="Media with a claim that were chosen again")
    changed: int = Field(description="Fields whose chosen value changed")
    waiting: int = Field(description="Chosen titles and authors waiting because copies are filed under the old name")
    disputed: int = Field(description="Fields chosen in a close contest")


# --- retrieval (slice 8, #205) -------------------------------------------------------------------------------------


class RequestIn(BaseModel):
    kind: str | None = Field(default=None, description="book or audiobook. Left out when `formats` is given")
    title: str
    authors: list[str] = Field(default_factory=list)
    isbn: str | None = Field(default=None, description="An ISBN or ASIN a media already has names the media wanted")
    asin: str | None = None
    formats: list[str] | None = Field(default=None, description="Get a work in these formats: book, audiobook or "
                                      "both. Each becomes its own media on the same work; `kind` is then ignored")
    work: str | None = Field(default=None, description="The work, as a search result gives it: openlibrary:OL27448W")
    series: str | None = Field(default=None, description="The series the work is in, as a search result gives it")
    series_position: float | None = None
    series_key: str | None = Field(default=None, description="The provider's key for the series, such as OL334747L")


class RequestResultOut(BaseModel):
    kind: str
    result: str = Field(description="made, wanted, already wanted or held")
    media: MediaOut
    notes: list[str] = Field(description="Anything that did not go through, such as a series it could not be put in")


class RequestOut(BaseModel):
    result: str = Field(description="made, wanted, already wanted or held (a held media is never re-wanted); for "
                        "several formats, the first one's")
    media: MediaOut
    results: list[RequestResultOut] = Field(default_factory=list, description="One for each format asked, when "
                                            "`formats` was given")


class WantedOut(BaseModel):
    media: MediaOut
    state: str = Field(description="searching, downloading, waiting, ingesting, attention, held or idle")
    label: str
    detail: str | None = Field(description="The reason it waits or needs attention, or when the next search is")
    progress: float | None = Field(description="0 to 1 while downloading")
    grab_id: int | None = Field(description="The grab in progress, if there is one")


class WantedPage(Page[WantedOut]):
    """One page of the wanted list, in the order the media were made."""


class CandidateOut(BaseModel):
    release_id: int = Field(description="Pass this to POST /media/{id}/grabs")
    title: str
    indexer: str
    protocol: str
    size: int | None
    seeders: int | None
    accepted: bool
    upgrade: bool = Field(default=False, description="A held copy is in a lower-ranked format than this release "
                          "states: only format counts")
    reason_code: str | None = Field(description="Why the library rejected it, from the closed list")
    reason: str | None


class SearchOut(BaseModel):
    candidates: list[CandidateOut] = Field(description="Accepted ones first, best first; then every rejected one")
    notes: list[str] = Field(description="Indexers that were not asked or did not answer, and why")


class SearchQuery(BaseModel):
    replace_copy_id: int | None = Field(default=None, description="Search to replace this held copy: a release is "
                                        "accepted only if its format ranks higher than the copy's")


class GrabIn(BaseModel):
    release_id: int
    replace_copy_id: int | None = Field(default=None, description="Replace this held copy with the release; it goes "
                                        "to the recycle area once the new copy is organized")
    force: bool = Field(default=False, description="Choose a release the library rejected anyway: your choice "
                                                   "overrides the rules and is recorded as yours")


class GrabOut(BaseModel):
    id: int
    media_id: int
    release_id: int
    release: str
    protocol: str
    client: str | None
    state: str = Field(description="grabbed, downloading, downloaded, imported, seeding, done, failed or cancelled")
    held: bool = Field(description="Waiting on a setup problem; never blocklisted, never counted")
    reason_code: str | None
    reason: str | None
    forced: bool
    intent: str = Field(description="fill, add or replace")
    progress: float
    created_at: str
    finished_at: str | None


class GrabPage(Page[GrabOut]):
    """One page of grabs, newest first."""


class BlockedOut(BaseModel):
    id: int
    release_name: str
    reason_code: str
    reason: str
    blocked_by: str
    created_at: str
    removed_at: str | None


class BlocklistPage(Page[BlockedOut]):
    """One page of the blocklist, newest first; a removed block stays, marked removed."""


class ConnectionOut(BaseModel):
    kind: str = Field(description="indexer, client, prowlarr, provider or notification")
    name: str
    ok: bool
    state: str
    reason_code: str | None
    reason: str | None
    detail: str | None


class ConnectionsOut(BaseModel):
    items: list[ConnectionOut]
    problems: int = Field(description="Indexers, clients and Prowlarr that are not well")


# --- want lists (slice 9, #218) ----------------------------------------------------------------------------


class WantListIn(BaseModel):
    kind: str = Field(description="book or audiobook: one kind to a list")
    text: str | None = Field(default=None, description="Pasted lines, one book to a line; or give csv instead")
    csv: str | None = Field(default=None, description="The text of a CSV file with a header row")
    roles: list[str] | None = Field(default=None, description="For a CSV: one role per column (title, author, isbn, "
                                    "asin, url or ignore). Left out, they are guessed from the headers")
    name: str | None = None


class WantListOut(BaseModel):
    id: int
    name: str
    kind: str
    source: str = Field(description="paste or csv")
    state: str = Field(description="matching, review, confirmed, done or discarded")
    created_by: str
    created_at: str
    counts: dict[str, int] = Field(description="Entries in each bucket: matched, held, wanted, ambiguous, unmatched, "
                                   "unverifiable, unparseable and pending (not looked at yet)")
    total: int
    looked_at: int = Field(description="Entries matched so far; matching runs a few a round in the background")
    confirmable: int = Field(description="Matched entries a confirmation would queue now")
    queued: int = Field(description="Confirmed entries waiting their turn to be wanted")
    open: int = Field(description="Entries still open or queued; the list is done at 0")


class WantListPage(Page[WantListOut]):
    """One page of want lists, newest first."""


class CandidateRecordOut(BaseModel):
    provider: str
    title: str
    authors: list[str]
    year: int | None
    isbn: str | None
    asin: str | None


class WantEntryOut(BaseModel):
    id: int
    position: int
    raw: str = Field(description="The line or row as it was given")
    title: str | None
    authors: list[str]
    isbn: str | None
    asin: str | None
    bucket: str
    state: str = Field(description="open, queued, done or discarded")
    candidates: list[CandidateRecordOut] = Field(description="What matching found: the match, the ambiguous ones "
                                                 "or the suggestions; `choose` takes one by its index")
    media_id: int | None
    reason_code: str | None
    reason: str | None
    alternative: str | None = Field(description="The other reading of a dashed line, in words")


class WantEntryPage(Page[WantEntryOut]):
    """One page of a list's entries in list order."""


class ConfirmOut(BaseModel):
    queued: int
    list: WantListOut


class ChooseIn(BaseModel):
    index: int = Field(description="Which of the entry's candidates, counted from 0")


class RematchIn(BaseModel):
    text: str | None = Field(default=None, description="The corrected line; left out, the line as it was")


class EntryQuery(PageParams):
    bucket: str | None = Field(default=None, description="Only entries in this bucket")


class FormatStateOut(BaseModel):
    state: str = Field(description="absent, idle, held, searching, downloading, waiting, attention or ingesting")
    label: str
    media_id: int | None = Field(description="The media in the library for this format, if there is one")
    detail: str | None = Field(description="Why it waits or needs attention, or when the next search is")


class WorkOut(BaseModel):
    work: str | None = Field(description="The provider's work, such as openlibrary:OL27448W; null for an audiobook "
                             "found by its ASIN")
    title: str
    authors: list[str]
    year: int | None
    isbn: str | None = Field(description="The one ISBN the work carries (the lowest ISBN-13); none for an audiobook")
    asin: str | None
    series: str | None
    position: float | None
    formats: list[str] = Field(description="What it can be got as: book, audiobook")
    ebook: FormatStateOut
    audiobook: FormatStateOut


class SeriesGroupOut(BaseModel):
    series_key: str = Field(description="The provider's key for the series, such as OL334747L")
    name: str
    authors: list[str]
    whole: bool = Field(description="False when the provider's list of the whole series could not be had")
    found: list[str] = Field(description="The works the search itself found, among the series' works")
    works: list[WorkOut] = Field(description="The series in reading order")


class WorksSearchOut(BaseModel):
    query: str
    typed: str = Field(description="text, isbn or asin: what the search was read as")
    from_cache: bool
    series: list[SeriesGroupOut]
    works: list[WorkOut] = Field(description="Works that are in no series, best match first")
    collections: list[WorkOut] = Field(description="Boxed sets, omnibuses and lists of titles, kept apart")
    notes: list[str]


class SeriesGetIn(BaseModel):
    formats: list[str] = Field(description="book, audiobook or both")


class SeriesGetPartOut(BaseModel):
    kind: str
    queued: int = Field(description="Books put in the paced queue: the library wants five a round, in reading order")
    held: int = Field(description="Skipped: already held")
    already_wanted: int = Field(description="Skipped: already wanted")
    want_list_id: int | None = Field(description="The want list made for this format; null when nothing was left")


class SeriesGetOut(BaseModel):
    name: str
    series_key: str
    parts: list[SeriesGetPartOut]


class WorksSearch(BaseModel):
    q: str = Field(description="A title, an author, a series, an ISBN or an ASIN")
    refresh: bool = Field(default=False, description="Ask the service again instead of using the cached answer")


class FollowEntryOut(BaseModel):
    id: int
    work: str
    title: str
    authors: list[str]
    position: float | None
    year: int | None
    origin: str = Field(description="backlist (on the list when the follow was made) or new (found by a later sync)")
    state: str = Field(description="listed, wanted, suggested, dismissed or excluded")
    reason: str | None = Field(description="Why an author follow left it out")


class FollowOut(BaseModel):
    id: int
    target: str = Field(description="series or author")
    provider_key: str = Field(description="Open Library's key: OL...L for a series, OL...A for an author")
    name: str
    formats: list[str]
    mode: str = Field(description="automatic or suggest")
    state: str = Field(description="active, paused, finished or ended")
    created_by: str
    last_synced_at: str | None
    last_sync_ok: bool
    last_sync_note: str | None
    suggestions: int
    entries: list[FollowEntryOut] | None = Field(default=None, description="Only in the answer for one follow")


class FollowPage(BaseModel):
    items: list[FollowOut]


class FollowIn(BaseModel):
    target: str = Field(description="series or author")
    key: str = Field(description="Open Library's key for the series (a search result gives it) or the author "
                     "(`GET /follows/authors` lists the candidates)")
    name: str | None = Field(default=None, description="The author's name, as the candidate gave it; an author only")
    formats: list[str] | None = Field(default=None, description="book, audiobook or both; left out, the formats "
                                      "already held")
    mode: str | None = Field(default=None, description="automatic (default for a series) or suggest (an author)")


class FollowPatch(BaseModel):
    mode: str | None = None
    formats: list[str] | None = None


class AuthorCandidateOut(BaseModel):
    key: str
    name: str
    work_count: int
    top_work: str | None


class AuthorCandidatePage(BaseModel):
    items: list[AuthorCandidateOut]


class SuggestionPage(BaseModel):
    items: list[FollowEntryOut]


class AuthorCandidateQuery(BaseModel):
    name: str = Field(description="The author's name; several people may share it")


class SyncOut(BaseModel):
    ok: bool
    new: int
    wanted: int
    suggested: int
    summary: str
    follow: FollowOut


class AcceptIn(BaseModel):
    formats: list[str] | None = Field(default=None, description="book, audiobook or both; left out, the follow's")


class AcceptOut(BaseModel):
    results: list[RequestResultOut]


class BackfillPartOut(BaseModel):
    kind: str
    to_get: list[FollowEntryOut]
    held: int
    already_wanted: int


class BackfillOut(BaseModel):
    parts: list[BackfillPartOut]


class BackfillDone(BaseModel):
    parts: list[SeriesGetPartOut]
