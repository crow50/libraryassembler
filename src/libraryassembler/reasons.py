"""The closed list of reasons (spec #69 section 7, rule 11).

A **reason** says why something was rejected, failed, blocklisted, paused, switched off, held for attention or
refused. Every reason is one code from this list, recorded on the provenance spine as the code plus a few
structured details (an offending value, what was expected, the rule or setting that fired). The sentence a person
reads is built from the code and its details when it is shown, never stored, so wording can improve without
touching history.

The list is closed: a code is added here, in one place, with its outcomes, its declared details and its sentence.
Codes are stored forever, so never rename or reuse one; ``tests/test_reasons.py`` pins the full list so a change is
a deliberate edit. Every other part of the library, the API (``reason`` in an RFC 9457 problem document) and the
MCP server use these codes and nothing else.

Two things have no code on purpose: a paused metadata lookup (a provider outage is not a failure), and anything
the spec does not list. Refusals described elsewhere in the spec (a review item already resolved, a bulk plan
that went stale, a client still in use, a root that failed its checks) are not in section 7 yet; add them here
when their slice builds them.

Run ``python -m libraryassembler.reasons`` to print the list as Markdown (``docs/reasons.md`` is that output).
"""
from __future__ import annotations

import re
import string
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


class Outcome(StrEnum):
    """What a reason can be the reason for. A reason names the outcomes it may be used with."""

    RELEASE_REJECTED = "release_rejected"  # a release judged and turned down before any grab
    GRAB_FAILED = "grab_failed"  # a grab that did not complete
    BLOCKLISTED = "blocklisted"  # a release put on the blocklist
    NEEDS_ATTENTION = "needs_attention"  # a state that waits for the household, with exactly one reason
    CONNECTION = "connection"  # an indexer, client or similar paused, switched off or unreachable
    INGESTION_ITEM_FAILED = "ingestion_item_failed"  # one item of an arrival that could not be organized
    REFUSED_UNDO = "refused_undo"  # an undo that was not done
    API = "api"  # an API or MCP call that was refused
    ACCOUNT = "account"  # a member, role, sign-in, password, API-key or household-setting action that was refused
    UPLOAD = "upload"  # an upload refused at the door, before anything was kept
    IN_REVIEW = "in_review"  # an item that waits for a person to look at it (a review is not a failure)
    MEDIA = "media"  # a media, identifier, series or field action on the library's own records that was refused
    MANUAL = "manual"  # something a member decided by hand


class Kind(StrEnum):
    """How a detail is stored and how it reads in a sentence."""

    TEXT = "text"  # a string, shown as is (clipped to ``max_length`` when it has one)
    NUMBER = "number"  # an integer
    SIZE = "size"  # a number of bytes, shown as "1.5 GB"
    DATE = "date"  # a moment, an ISO 8601 string or a datetime, shown in UTC as "2026-12-21 09:30 UTC"
    DURATION = "duration"  # a number of seconds, shown as "15 minutes"
    LIST = "list"  # a list of strings, shown joined by commas


@dataclass(frozen=True, slots=True)
class Detail:
    """One structured detail a reason carries."""

    name: str
    kind: Kind = Kind.TEXT
    optional: bool = False
    #: A client's or service's own message is kept as a quote of at most this many characters.
    max_length: int | None = None


@dataclass(frozen=True, slots=True)
class Reason:
    """One reason: its code, the outcomes that may use it, its details and the sentence built from them.

    A sentence is a template with ``{detail}`` placeholders. A part in double square brackets, such as
    ``[[ It said: “{message}”.]]``, is left out when any detail inside it is missing, which is how an optional
    detail reads.
    """

    code: str
    outcomes: frozenset[Outcome]
    details: tuple[Detail, ...]
    sentence: str

    def allows(self, outcome: Outcome) -> bool:
        return outcome in self.outcomes

    def prepare(self, details: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Check ``details`` against what this reason declares and return what to record (quotes clipped).

        Raises ``ValueError`` for a detail the reason does not declare or a required detail that is missing.
        """
        given = dict(details or {})
        declared = {detail.name: detail for detail in self.details}
        unknown = sorted(set(given) - set(declared))
        if unknown:
            raise ValueError(f"reason {self.code!r} does not declare the detail(s) {', '.join(unknown)}")
        present = {name: value for name, value in given.items() if not _blank(value)}
        missing = sorted(name for name, detail in declared.items() if not detail.optional and name not in present)
        if missing:
            raise ValueError(f"reason {self.code!r} needs the detail(s) {', '.join(missing)}")
        prepared = {}
        for name, value in present.items():
            limit = declared[name].max_length
            if limit is not None and isinstance(value, str):
                value = _clip(value, limit)
            prepared[name] = value
        return prepared

    def say(self, details: Mapping[str, Any] | None = None) -> str:
        """Build the sentence shown to a person from the recorded details."""
        prepared = self.prepare(details)
        declared = {detail.name: detail for detail in self.details}
        shown = {name: _show(declared[name].kind, value) for name, value in prepared.items()}
        template = _CLAUSE.sub(lambda clause: _clause(clause.group(1), shown), self.sentence)
        return template.format(**shown)


# --- building sentences -------------------------------------------------------------------------------------------

_CLAUSE = re.compile(r"\[\[(.*?)\]\]", re.DOTALL)


def template_fields(template: str) -> list[str]:
    """The ``{names}`` a template uses, in order."""
    return [name for _, name, _, _ in string.Formatter().parse(template) if name is not None]


def _clause(inner: str, shown: Mapping[str, str]) -> str:
    return inner if all(name in shown for name in template_fields(inner)) else ""


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _show(kind: Kind, value: Any) -> str:
    if kind is Kind.SIZE:
        return _size(int(value))
    if kind is Kind.DATE:
        return _moment(value)
    if kind is Kind.DURATION:
        return _duration(int(value))
    if kind is Kind.LIST:
        return ", ".join(str(item) for item in value)
    return str(value)


def _size(size: int) -> str:
    if size < 1000:
        return f"{size} bytes"
    number = float(size)
    for unit in ("KB", "MB", "GB"):
        number /= 1000
        if number < 1000 or unit == "GB":
            return f"{number:.1f} {unit}"
    raise AssertionError("unreachable")  # pragma: no cover


def _moment(value: Any) -> str:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _duration(seconds: int) -> str:
    for unit, length in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= length and seconds % length == 0:
            count = seconds // length
            return f"{count} {unit}{'' if count == 1 else 's'}"
    return f"{seconds} second{'' if seconds == 1 else 's'}"


# --- checking the list --------------------------------------------------------------------------------------------


def sentence_problems(reason: Reason) -> list[str]:
    """Everything wrong with a reason's sentence; the list is sound when this is empty for every reason."""
    problems = []
    if not reason.sentence.strip():
        return [f"{reason.code}: has no sentence"]
    declared = {detail.name: detail for detail in reason.details}
    try:
        parsed = list(string.Formatter().parse(reason.sentence))
    except ValueError as error:
        return [f"{reason.code}: the sentence is not a valid template ({error})"]
    for _, name, spec, conversion in parsed:
        if name is None:
            continue
        if not name.isidentifier() or spec or conversion:
            problems.append(f"{reason.code}: {{{name}}} must be a plain detail name")
        elif name not in declared:
            problems.append(f"{reason.code}: the sentence uses {{{name}}}, which the reason does not declare")
    inside = {name for clause in _CLAUSE.findall(reason.sentence) for name in template_fields(clause)}
    for name in sorted(set(template_fields(_CLAUSE.sub("", reason.sentence)))):
        if name in declared and declared[name].optional:
            problems.append(f"{reason.code}: optional detail {name!r} is used outside a [[ ]] clause")
    for name in sorted(inside):
        if name in declared and not declared[name].optional:
            problems.append(f"{reason.code}: required detail {name!r} sits in a [[ ]] clause for no reason")
    return problems


# --- the list -----------------------------------------------------------------------------------------------------

OUT = Outcome  # short aliases, used only in the table below
T, N, S, D, U, L = Kind.TEXT, Kind.NUMBER, Kind.SIZE, Kind.DATE, Kind.DURATION, Kind.LIST

#: A client's or service's own words are kept as a quote of at most this many characters (PROPOSED, spec 7).
QUOTE_LENGTH = 200


def _reason(code: str, outcomes: set[Outcome], details: list[Detail], sentence: str) -> Reason:
    return Reason(code, frozenset(outcomes), tuple(details), sentence)


def _quote(name: str) -> Detail:
    return Detail(name, T, optional=True, max_length=QUOTE_LENGTH)


_REASONS = [
    # Release rejected before a grab (4.6)
    _reason("release_name_ambiguous", {OUT.RELEASE_REJECTED},
            [Detail("release_name"), Detail("problem", optional=True)],
            "The release name “{release_name}” does not make clear which media it is[[ ({problem})]], so it was "
            "skipped instead of guessed."),
    _reason("release_name_mismatch", {OUT.RELEASE_REJECTED}, [Detail("release_name"), Detail("expected")],
            "The release name “{release_name}” does not match “{expected}”."),
    _reason("release_wrong_kind", {OUT.RELEASE_REJECTED}, [Detail("value"), Detail("expected")],
            "The release is of kind “{value}”, but kind “{expected}” was wanted."),
    _reason("release_password_protected", {OUT.RELEASE_REJECTED}, [Detail("release_name")],
            "The release “{release_name}” is password protected, so its files could not be read."),
    _reason("release_size_implausible", {OUT.RELEASE_REJECTED},
            [Detail("size", S), Detail("min_size", S), Detail("max_size", S)],
            "The release is {size}, outside the plausible range of {min_size} to {max_size}."),
    _reason("release_format_not_listed", {OUT.RELEASE_REJECTED},
            [Detail("value"), Detail("kind"), Detail("expected", L)],
            "The release is {value}, which is not on the {kind} format list ({expected})."),
    _reason("release_edition_not_met", {OUT.RELEASE_REJECTED},
            [Detail("field"), Detail("value"), Detail("expected")],
            "The release says {field} “{value}”, but this media was asked for with {field} “{expected}”."),
    _reason("release_on_blocklist", {OUT.RELEASE_REJECTED}, [Detail("blocked_at", D), Detail("blocked_by")],
            "The release is on the blocklist, added {blocked_at} by {blocked_by}."),
    _reason("release_not_an_upgrade", {OUT.RELEASE_REJECTED}, [Detail("value"), Detail("held")],
            "A {value} copy ranks no higher than the {held} copy already held, so it is not an upgrade."),

    # Grab failed (4.6); the ones that blocklist are also BLOCKLISTED
    _reason("grab_client_refused", {OUT.GRAB_FAILED}, [Detail("client"), _quote("client_message")],
            "{client} refused to add the release.[[ It said: “{client_message}”.]]"),
    _reason("grab_usenet_failure", {OUT.GRAB_FAILED, OUT.BLOCKLISTED}, [Detail("client"), _quote("client_message")],
            "{client} reported that the Usenet download failed.[[ It said: “{client_message}”.]]"),
    _reason("grab_torrent_error", {OUT.GRAB_FAILED, OUT.BLOCKLISTED}, [Detail("client"), _quote("client_message")],
            "{client} reported an error, or files are missing, for the torrent.[[ It said: “{client_message}”.]]"),
    _reason("grab_stalled", {OUT.GRAB_FAILED, OUT.BLOCKLISTED}, [Detail("timeout", U)],
            "The download made no progress for {timeout}, the stall timeout, so it was removed."),
    _reason("grab_metadata_never_resolved", {OUT.GRAB_FAILED, OUT.BLOCKLISTED}, [Detail("timeout", U)],
            "The torrent's metadata was not found within {timeout}, so it was removed."),
    _reason("grab_verification_mismatch", {OUT.GRAB_FAILED, OUT.BLOCKLISTED}, [Detail("value"), Detail("expected")],
            "The downloaded files say “{value}”, not the wanted “{expected}”."),
    _reason("grab_no_target_copy", {OUT.GRAB_FAILED}, [Detail("title")],
            "No copy of “{title}” was filed from this download."),

    # Needs attention: exactly one reason (spec rule 8)
    _reason("attention_retry_cap_reached", {OUT.NEEDS_ATTENTION}, [Detail("cap", N)],
            "The retry cap of {cap} failed downloads was reached, so the library stopped searching. "
            "It is still wanted."),
    _reason("attention_path_mapping_missing", {OUT.NEEDS_ATTENTION}, [Detail("client"), Detail("path")],
            "{client} finished a download at “{path}”, which no path mapping covers. Add one and the library "
            "carries on."),
    _reason("attention_ambiguous_recovery", {OUT.NEEDS_ATTENTION}, [Detail("source"), Detail("destination")],
            "After a restart the library could not tell whether moving “{source}” to “{destination}” had "
            "finished. Nothing was deleted; check both places."),

    # Connection (4.6, 4.14)
    _reason("connection_paused", {OUT.CONNECTION}, [Detail("connection"), Detail("backoff", U), Detail("next_try", D)],
            "{connection} is paused for {backoff} after a failure; the next try is at {next_try}."),
    _reason("connection_off_authentication_failed", {OUT.CONNECTION}, [Detail("connection")],
            "{connection} was switched off because it refused the library's credentials."),
    _reason("connection_off_suspended", {OUT.CONNECTION}, [Detail("connection")],
            "{connection} was switched off because the service reports the account as suspended."),
    _reason("connection_off_gone_from_prowlarr", {OUT.CONNECTION}, [Detail("connection")],
            "{connection} was switched off because Prowlarr no longer lists it."),
    _reason("connection_off_by_admin", {OUT.CONNECTION}, [Detail("connection")],
            "{connection} was switched off by an admin."),
    _reason("connection_off_failed_test_on_save", {OUT.CONNECTION}, [Detail("connection"), _quote("error")],
            "{connection} was saved switched off because its test failed.[[ It said: “{error}”.]]"),
    _reason("connection_client_unreachable", {OUT.CONNECTION}, [Detail("connection"), _quote("error")],
            "{connection} cannot be reached.[[ It said: “{error}”.]]"),
    _reason("connection_completed_folder_unreachable", {OUT.CONNECTION}, [Detail("connection"), Detail("path")],
            "The completed folder “{path}” of {connection} cannot be reached through its path mapping."),

    # Ingestion item failed (4.8)
    _reason("ingest_unreadable_or_corrupt", {OUT.INGESTION_ITEM_FAILED}, [Detail("path"), _quote("error")],
            "“{path}” cannot be read or is corrupt.[[ The reader said: “{error}”.]]"),
    _reason("ingest_unsupported_format", {OUT.INGESTION_ITEM_FAILED}, [Detail("path"), Detail("value")],
            "“{path}” is a {value} file, a format the library does not support."),
    _reason("ingest_destination_unworkable", {OUT.INGESTION_ITEM_FAILED}, [Detail("path"), Detail("problem")],
            "No workable destination was found for “{path}”: {problem}."),
    _reason("ingest_retries_used_up", {OUT.INGESTION_ITEM_FAILED}, [Detail("attempts", N), _quote("error")],
            "Organizing failed {attempts} times and was given up on.[[ The last error was: “{error}”.]]"),

    # Refused undo (4.3)
    _reason("undo_file_changed", {OUT.REFUSED_UNDO}, [Detail("path")],
            "The file at “{path}” has changed since it was moved, so the move was not undone."),
    _reason("undo_place_taken", {OUT.REFUSED_UNDO}, [Detail("path")],
            "The original place “{path}” is now occupied, so nothing was moved back."),
    _reason("undo_not_placed", {OUT.REFUSED_UNDO}, [Detail("what")],
            "{what} is not in the library, so there is nothing to undo."),
    _reason("undo_admin_only", {OUT.REFUSED_UNDO}, [Detail("action")],
            "{action} can be undone only by an admin."),

    # API (4.15, docs/api.md)
    _reason("api_key_revoked", {OUT.API}, [Detail("key_id"), Detail("revoked_at", D)],
            "The API key {key_id} was revoked on {revoked_at}."),
    _reason("api_key_expired", {OUT.API}, [Detail("key_id"), Detail("expired_at", D)],
            "The API key {key_id} expired on {expired_at}."),
    _reason("api_scope_too_small", {OUT.API}, [Detail("key_id"), Detail("scope"), Detail("required")],
            "The API key {key_id} is {scope} and cannot do this; it would need to be {required}."),
    _reason("api_switched_off", {OUT.API}, [],
            "An admin has switched the API off."),
    _reason("api_rate_limited", {OUT.API}, [Detail("limit", N), Detail("window", U), Detail("retry_after", U)],
            "The API key made more than {limit} requests in {window}; try again in {retry_after}."),

    # Members, roles and sign-in (4.1). Not in section 7's list: slice 1 adds them, as the module's note says.
    _reason("role_admin_only", {OUT.ACCOUNT}, [Detail("area")],
            "Only an admin may change {area}."),
    _reason("member_last_admin", {OUT.ACCOUNT}, [Detail("member"), Detail("action")],
            "{member} is the last admin and cannot be {action}. Make another member an admin first."),
    _reason("member_not_removed", {OUT.ACCOUNT}, [Detail("member")],
            "{member} has not been removed, so there is nothing to restore."),
    _reason("member_name_taken", {OUT.ACCOUNT}, [Detail("name")],
            "There is already a member called “{name}”."),
    _reason("member_name_invalid", {OUT.ACCOUNT}, [Detail("problem")],
            "A member's name {problem}."),
    _reason("api_key_label_invalid", {OUT.ACCOUNT}, [Detail("problem")],
            "An API key's label {problem}."),
    _reason("api_key_choice_invalid", {OUT.ACCOUNT}, [Detail("field")],
            "The {field} chosen for the key is not one of the choices."),
    _reason("setting_invalid", {OUT.ACCOUNT}, [Detail("setting"), Detail("problem")],
            "The setting “{setting}” {problem}."),
    _reason("kind_not_set_up", {OUT.ACCOUNT}, [Detail("kind")],
            "{kind} are not set up yet: they have no root folder. An admin can set one under Settings, Library."),
    _reason("root_not_absolute", {OUT.ACCOUNT}, [Detail("path")],
            "“{path}” is not a full path. A library root starts with /."),
    _reason("root_missing", {OUT.ACCOUNT}, [Detail("path")],
            "The folder “{path}” does not exist, or is not a folder. Make it first, then save the root."),
    _reason("root_not_writable", {OUT.ACCOUNT}, [Detail("path"), _quote("error")],
            "The library cannot write to “{path}”. It must be able to make files and folders there before anything "
            "is organized into it.[[ The system said: “{error}”.]]"),
    _reason("root_no_hardlink", {OUT.ACCOUNT}, [Detail("path"), _quote("error")],
            "“{path}” does not accept a hardlink, so torrents could not keep seeding from it and organizing could not "
            "keep one copy on disk. Choose a folder on a filesystem that supports hardlinks.[[ The system said: "
            "“{error}”.]]"),
    _reason("root_overlaps_other", {OUT.ACCOUNT}, [Detail("path"), Detail("other")],
            "The roots “{path}” and “{other}” are the same folder, or one is inside the other. Each kind needs a "
            "folder of its own."),
    # Media and identifiers (4.5, slice 4, #134). Not in section 7's list: slice 4 adds them, as the module's note says.
    _reason("media_not_found", {OUT.MEDIA}, [Detail("media_id", N)],
            "There is no media {media_id} in the library."),
    _reason("media_title_invalid", {OUT.MEDIA}, [Detail("problem")],
            "A media's title {problem}."),
    _reason("media_kind_invalid", {OUT.MEDIA}, [Detail("kind")],
            "“{kind}” is not a kind of media. The kinds are book and audiobook."),
    _reason("identifier_invalid", {OUT.MEDIA}, [Detail("scheme"), Detail("value"), Detail("problem")],
            "“{value}” is not a usable {scheme} identifier: it {problem}."),
    _reason("identifier_held", {OUT.MEDIA}, [Detail("scheme"), Detail("value"), Detail("media_id", N),
                                             Detail("title")],
            "The {scheme} {value} already belongs to “{title}” (media {media_id}). An identifier names one media."),
    _reason("media_field_invalid", {OUT.MEDIA}, [Detail("field"), Detail("problem")],
            "The {field} {problem}."),
    _reason("media_nothing_to_revert", {OUT.MEDIA}, [Detail("field")],
            "The {field} has only ever had one value, so there is nothing to go back to."),
    _reason("series_name_invalid", {OUT.MEDIA}, [Detail("problem")],
            "A series' name {problem}."),
    _reason("series_not_found", {OUT.MEDIA}, [Detail("series_id", N)],
            "There is no series {series_id} in the library."),
    _reason("cover_invalid", {OUT.UPLOAD}, [Detail("problem")],
            "The picture {problem}."),
    _reason("cover_not_available", {OUT.MEDIA}, [Detail("source"), Detail("title")],
            "“{title}” has no {source} cover to choose."),
    _reason("series_not_linked", {OUT.MEDIA}, [Detail("media_id", N), Detail("title")],
            "“{title}” (media {media_id}) is not in that series."),
    _reason("series_position_invalid", {OUT.MEDIA}, [Detail("problem")],
            "A place in a series {problem}."),
    _reason("series_ids_disagree", {OUT.MEDIA}, [Detail("first"), Detail("second")],
            "The series ids given point at two different series, “{first}” and “{second}”. Give one, or merge the "
            "series first."),
    _reason("lookup_empty", {OUT.MEDIA}, [],
            "Give an ISBN, a title or an author to look up."),
    _reason("media_no_isbn", {OUT.MEDIA}, [Detail("title")],
            "“{title}” has no ISBN or ASIN, so there is nothing to look it up by. Add one to it, or find it by title."),
    _reason("metadata_providers_off", {OUT.MEDIA}, [],
            "Every metadata service is switched off. An admin can switch one on under Settings, Metadata."),
    # Uploads refused at the door (4.8, slice 6, #144)
    _reason("upload_nothing", {OUT.UPLOAD}, [],
            "No files were chosen to upload."),
    _reason("upload_no_parts", {OUT.UPLOAD}, [Detail("kind"), Detail("formats", L)],
            "None of these files is in a format the library accepts for {kind}. It accepts: {formats}."),
    _reason("upload_too_many_files", {OUT.UPLOAD}, [Detail("count", N), Detail("maximum", N)],
            "There are {count} files chosen, and a browser upload takes at most {maximum}. The drop folder takes "
            "more."),
    _reason("upload_file_too_big", {OUT.UPLOAD}, [Detail("path"), Detail("maximum", S)],
            "“{path}” is larger than the {maximum} a browser upload takes. The drop folder takes larger files."),
    _reason("upload_format_not_listed", {OUT.UPLOAD},
            [Detail("path"), Detail("extension"), Detail("kind"), Detail("formats", L)],
            "“{path}” is a {extension} file, which {kind} do not take. They take: {formats}, and a cover, cue sheet "
            "or note can come along."),
    _reason("upload_name_invalid", {OUT.UPLOAD}, [Detail("name"), Detail("problem")],
            "The file name “{name}” {problem}."),

    _reason("arrival_not_found", {OUT.UPLOAD}, [Detail("arrival_id", N)],
            "There is no arrival {arrival_id}."),

    # Items that wait for a person (4.8). A review is not a failure.
    _reason("review_exact_duplicate", {OUT.IN_REVIEW}, [Detail("title"), Detail("copy_id", N)],
            "Every file in this is already held, byte for byte, as copy {copy_id} of “{title}”. Nothing was organized "
            "and the files are where they arrived."),
    _reason("review_ambiguous_split", {OUT.IN_REVIEW}, [Detail("label"), Detail("problem")],
            "“{label}” {problem}, so the library cannot tell where one book ends and the next begins."),
    _reason("review_weak_evidence", {OUT.IN_REVIEW}, [Detail("label")],
            "Nothing in “{label}” says what book it is except its file name, which is not enough to go on."),
    _reason("review_grab_target", {OUT.IN_REVIEW}, [Detail("label"), Detail("title"), Detail("media_id", N)],
            "“{label}” was downloaded for “{title}”. Check that it is the right book before filing it."),
    _reason("review_bundle_unknown_book", {OUT.IN_REVIEW}, [Detail("label"), Detail("series")],
            "“{label}” came in a bundle of “{series}” but is none of the books the library knows in that series, so it "
            "waits for a look instead of being added as a new book."),
    _reason("review_conflicting_identifiers", {OUT.IN_REVIEW}, [Detail("label"), Detail("first"), Detail("second")],
            "The identifiers in “{label}” name two different books, “{first}” and “{second}”, so the library cannot "
            "tell which it is."),
    _reason("review_name_collision", {OUT.IN_REVIEW}, [Detail("label"), Detail("folder")],
            "“{label}” would go in “{folder}”, and that folder, and every way of telling a second copy apart "
            "from it, is already taken. Nothing was overwritten."),
    _reason("review_undone", {OUT.IN_REVIEW}, [Detail("label")],
            "“{label}” was taken back out of the library and waits where it arrived until a person decides what "
            "to do with it."),
    _reason("review_held_media", {OUT.IN_REVIEW}, [Detail("label"), Detail("title"), Detail("media_id", N)],
            "“{label}” looks like “{title}”, which the library already holds. Replace the held copy with it, keep "
            "both, or leave this one out."),
    _reason("review_near_match", {OUT.IN_REVIEW}, [Detail("label"), Detail("title"), Detail("media_id", N)],
            "“{label}” has the same title as “{title}” (media {media_id}) but not the same authors or identifier, so "
            "it may or may not be the same book."),
    _reason("part_not_found", {OUT.MEDIA}, [Detail("copy_id", N), Detail("position", N)],
            "Copy {copy_id} has no file {position} that can be given back."),
    _reason("copy_not_found", {OUT.MEDIA}, [Detail("copy_id", N)],
            "There is no copy {copy_id} in the library."),
    # The recycle area (4.10, #189): taking a copy out of the library and bringing it back.
    _reason("recycle_admin_only", {OUT.MEDIA}, [Detail("action")],
            "{action} is for an admin, or for the member who brought the copy in."),
    _reason("recycle_copy_not_organized", {OUT.MEDIA}, [Detail("copy_id", N), Detail("state")],
            "Copy {copy_id} is {state}, not settled in the library, so it cannot be removed."),
    _reason("recycle_file_missing", {OUT.MEDIA}, [Detail("path")],
            "“{path}” is not where the library put it, so the copy was not removed. Nothing was moved."),
    _reason("recycle_not_found", {OUT.MEDIA}, [Detail("what")],
            "{what} is not in the recycle area."),
    _reason("recycle_not_restorable", {OUT.MEDIA}, [Detail("state")],
            "This copy cannot be restored: it is {state}."),
    _reason("restore_place_taken", {OUT.MEDIA}, [Detail("path")],
            "“{path}” is now taken, so the copy was not restored. Nothing was moved."),
    _reason("restore_file_changed", {OUT.MEDIA}, [Detail("path")],
            "The file for “{path}” in the recycle area is gone or has changed since the copy was removed, so the "
            "copy was not restored. Nothing was moved."),
    # Connections: indexers, download clients and path mappings (4.6, #199).
    _reason("connection_invalid", {OUT.ACCOUNT}, [Detail("what"), Detail("problem")],
            "The {what} {problem}."),
    _reason("connection_not_found", {OUT.ACCOUNT}, [Detail("what")],
            "{what} does not exist."),
    _reason("connection_name_taken", {OUT.ACCOUNT}, [Detail("name")],
            "There is already a connection called “{name}”. Names are how the pages and History tell them apart."),
    _reason("connection_gone", {OUT.ACCOUNT}, [Detail("name")],
            "Prowlarr no longer lists “{name}”, so it cannot be switched on. Add it to Prowlarr again and it comes "
            "back by itself."),
    _reason("connection_from_prowlarr", {OUT.ACCOUNT}, [Detail("name")],
            "“{name}” is read from Prowlarr, so the library does not delete it. Switch it off here, or remove it in "
            "Prowlarr."),
    _reason("client_in_use", {OUT.ACCOUNT}, [Detail("name"), Detail("grabs", kind=L)],
            "“{name}” is still downloading {grabs}, so it cannot be removed yet."),
    _reason("connection_has_history", {OUT.ACCOUNT}, [Detail("name")],
            "“{name}” has releases and blocks that name it, which are kept, so it is not deleted. Switch it off "
            "instead."),
    _reason("blocklist_entry_not_found", {OUT.MEDIA}, [Detail("entry_id", N)],
            "There is no blocklist entry {entry_id}."),
    _reason("blocklist_entry_removed", {OUT.MEDIA}, [Detail("release_name")],
            "“{release_name}” is not on the blocklist any more."),
    _reason("release_not_found", {OUT.MEDIA}, [Detail("release_id", N)],
            "There is no release {release_id}; search again to see what is offered now."),
    _reason("grab_already_in_progress", {OUT.MEDIA}, [Detail("title")],
            "“{title}” is already being fetched. Cancel that first to choose another release."),
    _reason("grab_not_found", {OUT.MEDIA}, [Detail("grab_id", N)],
            "There is no grab {grab_id}."),
    _reason("grab_not_cancellable", {OUT.MEDIA}, [Detail("grab_id", N), Detail("state")],
            "Grab {grab_id} is {state}, so there is nothing left to cancel."),
    # Want lists (4.7, #215).
    _reason("wantlist_empty", {OUT.MEDIA}, [],
            "There is nothing in it: paste at least one line, one book to a line."),
    _reason("wantlist_too_big", {OUT.MEDIA}, [Detail("what"), Detail("maximum")],
            "A want list takes at most {maximum}, and this is {what}. Split it into two lists."),
    _reason("wantlist_csv_unreadable", {OUT.MEDIA}, [Detail("problem")],
            "The file is not a CSV the library can read: {problem}."),
    _reason("wantlist_csv_mapping", {OUT.MEDIA}, [Detail("problem")],
            "The columns are not set: this {problem}."),
    _reason("wantlist_not_found", {OUT.MEDIA}, [Detail("list_id", N)],
            "There is no want list {list_id}."),
    _reason("want_entry_unreadable", {OUT.MEDIA}, [Detail("problem")],
            "This line {problem}."),
    _reason("want_entry_providers_down", {OUT.MEDIA}, [],
            "No metadata service answered, so this could not be checked. The library tries again by itself."),
    _reason("want_entry_audiobook_needs_asin", {OUT.MEDIA}, [],
            "An audiobook cannot be found by its title until Hardcover is set up. Paste its ASIN or its Audible "
            "address, or use Add anyway."),
    _reason("want_entry_isbn_on_audiobook", {OUT.MEDIA}, [],
            "An ISBN names the ebook, not the audiobook, so it cannot identify an audiobook. Paste its ASIN or its "
            "Audible address, or use Add anyway."),
    _reason("want_entry_asin_on_book", {OUT.MEDIA}, [],
            "An ASIN names an audiobook, so it cannot identify a book on a list of books. Paste an ISBN, or make a "
            "list of audiobooks."),
    _reason("want_entry_library_several", {OUT.MEDIA}, [Detail("title")],
            "More than one media in the library is exactly “{title}” by these authors, so the library cannot tell "
            "which one is meant."),
    _reason("wantlist_closed", {OUT.MEDIA}, [Detail("name"), Detail("state")],
            "“{name}” is {state}, so nothing more can be done to it."),
    _reason("wantlist_still_matching", {OUT.MEDIA}, [Detail("count", N)],
            "The library has not looked at {count} of the entries yet. Confirm when it has finished matching."),
    _reason("wantlist_nothing_matched", {OUT.MEDIA}, [Detail("name")],
            "Nothing in “{name}” is matched, so there is nothing to confirm. Choose a candidate, add one anyway, or "
            "correct a line and match it again."),
    _reason("follow_not_found", {OUT.MEDIA}, [Detail("follow_id", N)], "There is no follow {follow_id}."),
    _reason("follow_exists", {OUT.MEDIA}, [Detail("name")],
            "“{name}” is already followed. Look at it on the Follows page."),
    _reason("follow_unavailable", {OUT.MEDIA}, [Detail("why")],
            "It cannot be followed: {why}. Switch on Open Library in Settings, Metadata."),
    _reason("follow_mode_invalid", {OUT.MEDIA}, [Detail("mode")],
            "“{mode}” is not a way to follow. Choose automatic or suggest."),
    _reason("follow_ended", {OUT.MEDIA}, [Detail("name")],
            "“{name}” is not followed any more, so nothing can be changed on it. Follow it again to start over."),
    _reason("follow_entry_not_found", {OUT.MEDIA}, [Detail("entry_id", N)],
            "There is no entry {entry_id} in any follow."),
    _reason("follow_entry_not_suggested", {OUT.MEDIA}, [Detail("title"), Detail("state")],
            "“{title}” is {state}, not a suggestion any more, so it cannot be answered again. Look at the follow "
            "again."),
    _reason("follow_nothing_to_backfill", {OUT.MEDIA}, [Detail("name")],
            "Everything in the back catalogue of “{name}” is already held or wanted, so there is nothing to add."),
    _reason("series_not_listed", {OUT.MEDIA}, [Detail("name")],
            "The library has no list of the books in “{name}”, so it cannot get them all. Open Library may not list "
            "this series; get the books one at a time."),
    _reason("series_nothing_to_get", {OUT.MEDIA}, [Detail("name"), Detail("formats")],
            "Every book of “{name}” is already held or wanted as {formats}, so there is nothing to add."),
    _reason("want_entry_not_found", {OUT.MEDIA}, [Detail("entry_id", N)],
            "There is no entry {entry_id} in this list."),
    _reason("want_entry_not_open", {OUT.MEDIA}, [Detail("what")],
            "This entry is {what}, so that cannot be done to it now. Look at the list again."),
    _reason("want_entry_no_candidate", {OUT.MEDIA}, [Detail("number", N), Detail("count", N)],
            "There is no candidate {number}: this entry has {count}."),
    _reason("want_entry_nothing_to_add", {OUT.MEDIA}, [Detail("line")],
            "“{line}” has no title, ISBN or ASIN to make a book from. Correct the line and match it again."),
    # Merging two media (4.10, #190).
    _reason("merge_admin_only", {OUT.MEDIA}, [Detail("action")],
            "{action} is for an admin."),
    _reason("merge_same_media", {OUT.MEDIA}, [Detail("media_id", N), Detail("title")],
            "“{title}” (media {media_id}) cannot be merged into itself."),
    _reason("merge_kind_differs", {OUT.MEDIA}, [Detail("title"), Detail("kind"), Detail("into_title"),
                                                Detail("into_kind")],
            "“{title}” is a {kind} and “{into_title}” is {into_kind}. A book and an audiobook are different media, "
            "so only two of the same kind can be merged."),
    _reason("media_merged", {OUT.MEDIA}, [Detail("media_id", N), Detail("title"), Detail("into_id", N),
                                          Detail("into_title")],
            "“{title}” (media {media_id}) was merged into “{into_title}” (media {into_id}), so it can no longer be "
            "changed or merged. Use “{into_title}”, or undo the merge."),
    # Deleting a book for good (EJ, 28 Dec).
    _reason("delete_admin_only", {OUT.MEDIA}, [Detail("action")],
            "{action} is for an admin."),
    _reason("delete_has_merged", {OUT.MEDIA}, [Detail("media_id", N), Detail("title")],
            "“{title}” (media {media_id}) has another media merged into it, and deleting it would take that one's "
            "copies and identifiers with it. Undo the merge first."),
    _reason("delete_not_settled", {OUT.MEDIA}, [Detail("media_id", N), Detail("title")],
            "“{title}” (media {media_id}) has a copy that is being moved right now. Try again in a moment."),
    # The review queue (slice 6, #262).
    _reason("review_item_not_found", {OUT.MEDIA}, [Detail("item_id", N)],
            "There is no item {item_id} in review."),
    _reason("review_item_resolved", {OUT.MEDIA}, [Detail("label"), Detail("state")],
            "“{label}” is not waiting for a decision any more: it is {state}. Nothing was changed."),
    _reason("review_candidate_invalid", {OUT.MEDIA}, [],
            "That is not one of the candidates the page offered. Pick one again."),
    _reason("review_wrong_kind", {OUT.MEDIA}, [Detail("label"), Detail("title"), Detail("kind")],
            "“{title}” is not a {kind}, so “{label}” cannot be it."),
    _reason("review_nothing_to_undo", {OUT.MEDIA}, [Detail("label")],
            "There is no decision on “{label}” to take back."),
    _reason("bulk_job_not_found", {OUT.MEDIA}, [Detail("job_id", N)],
            "There is no bulk job {job_id}."),
    _reason("bulk_job_not_ready", {OUT.MEDIA}, [Detail("job_id", N), Detail("state")],
            "Job {job_id} is {state}, so that cannot be done with it now. Nothing was changed."),
    _reason("bulk_nothing_to_undo", {OUT.MEDIA}, [Detail("job_id", N)],
            "Job {job_id} has not finished moving anything, so there is nothing to take back."),
    _reason("backup_failed", {OUT.ACCOUNT}, [Detail("problem")],
            "The backup could not be made ({problem})."),
    _reason("opds_key_not_read_only", {OUT.API}, [Detail("key_id")],
            "Key {key_id} can change the library, so it is not accepted by a reader app. Make a read-only key on "
            "your account page and use that as the password."),
    _reason("opds_name_differs", {OUT.API}, [],
            "The user name is not the member the key belongs to."),
    _reason("merge_not_merged", {OUT.MEDIA}, [Detail("media_id", N), Detail("title")],
            "“{title}” (media {media_id}) has not been merged into another media, so there is nothing to undo."),
    _reason("merge_undo_blocked", {OUT.MEDIA}, [Detail("title"), Detail("problem")],
            "The merge of “{title}” cannot be undone yet: {problem}. Nothing was changed."),
    _reason("history_filter_invalid", {OUT.MEDIA}, [Detail("field"), Detail("problem")],
            "The History filter {field} {problem}."),
    _reason("folder_not_found", {OUT.ACCOUNT}, [Detail("path")],
            "The folder “{path}” does not exist, is not a folder, or cannot be read."),
    _reason("folder_name_invalid", {OUT.ACCOUNT}, [Detail("problem")],
            "A folder's name {problem}."),
    _reason("folder_not_creatable", {OUT.ACCOUNT}, [Detail("path"), Detail("error")],
            "The folder “{path}” could not be made: {error}."),
    _reason("password_too_short", {OUT.ACCOUNT}, [Detail("minimum", N)],
            "The password is too short: it needs at least {minimum} characters."),
    _reason("password_too_common", {OUT.ACCOUNT}, [],
            "That password is on the list of common passwords, so it is too easy to guess. Choose another."),
    _reason("password_current_wrong", {OUT.ACCOUNT}, [],
            "The current password is not right."),
    _reason("setup_code_invalid", {OUT.ACCOUNT}, [],
            "The setup code is not right, or it has been used. Look at the console the server was started from; "
            "each start prints a new one."),
    _reason("setup_closed", {OUT.ACCOUNT}, [],
            "The library already has an admin, so first-run setup is closed."),
    _reason("sign_in_refused", {OUT.ACCOUNT}, [],
            "The name or the password is not right."),
    _reason("proxy_member_unknown", {OUT.ACCOUNT}, [Detail("name", T, max_length=100)],
            "The proxy signed in “{name}”, who is not a member of this household. Ask an admin to add them."),
    _reason("attempts_slowed", {OUT.ACCOUNT, OUT.API}, [Detail("retry_after", U)],
            "Too many failed attempts. Try again in {retry_after}."),
    _reason("csrf_refused", {OUT.ACCOUNT}, [],
            "The form could not be checked: its security token was missing or out of date. Reload the page and "
            "try again."),
    _reason("api_key_invalid", {OUT.API}, [],
            "The API key was not recognised. Send the whole key, starting with la_, as a Bearer token in the "
            "Authorization header."),
    _reason("api_key_missing", {OUT.API}, [],
            "This call needs an API key in the Authorization header. The API does not accept a signed-in "
            "browser session or a proxy header."),

    # Manual (4.6)
    _reason("manual_blocked_by_member", {OUT.MANUAL, OUT.BLOCKLISTED},
            [Detail("member"), Detail("note", T, optional=True, max_length=QUOTE_LENGTH)],
            "{member} blocked this release.[[ Note: “{note}”.]]"),
    _reason("grab_not_markable", {OUT.MEDIA}, [Detail("grab_id", N), Detail("state")],
            "Download {grab_id} is already {state}, so there is nothing to mark as failed."),
    _reason("manual_block_removed", {OUT.MANUAL}, [Detail("member")],
            "{member} removed this release from the blocklist."),
    _reason("manual_forced_pick", {OUT.MANUAL}, [Detail("member")],
            "{member} chose this release by hand, overriding the rules."),
]

REASONS: Mapping[str, Reason] = {reason.code: reason for reason in _REASONS}


class UnknownReason(KeyError):
    """Raised for a code that is not on the list."""


def get(code: str) -> Reason:
    """The reason with this code, or ``UnknownReason``: the list is closed."""
    try:
        return REASONS[code]
    except KeyError:
        raise UnknownReason(f"{code!r} is not a reason code") from None


def record(code: str, outcome: Outcome, details: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Check a reason for use with an outcome and return the details to record on the spine.

    Raises ``UnknownReason``, or ``ValueError`` when the outcome may not use the code or the details do not fit.
    """
    reason = get(code)
    if not reason.allows(outcome):
        allowed = ", ".join(sorted(reason.outcomes))
        raise ValueError(f"reason {code!r} may not be used for {outcome.value} (only {allowed})")
    return reason.prepare(details)


def sentence(code: str, details: Mapping[str, Any] | None = None) -> str:
    """The sentence a person reads for a recorded reason."""
    return get(code).say(details)


def codes_for(outcome: Outcome) -> list[str]:
    """The codes that may be used with an outcome, in list order."""
    return [code for code, reason in REASONS.items() if reason.allows(outcome)]


# --- the list as a document ---------------------------------------------------------------------------------------


def render_markdown() -> str:
    """The list as the table in ``docs/reasons.md``."""
    lines = [
        "# Reasons",
        "",
        "<!-- Generated from src/libraryassembler/reasons.py: edit the code, then run "
        "`python -m libraryassembler.reasons > docs/reasons.md`. A test keeps this file in step. -->",
        "",
        "The closed list of reasons from section 7 of the v1 spec ([#69](https://github.com/crow50/libraryassembler/"
        "issues/69)), with the code names fixed in slice 0 ([#78](https://github.com/crow50/libraryassembler/"
        "issues/78)), and the account group that slice 1 adds for members, roles, sign-in and API keys. "
        "Each reason is recorded on the provenance spine as its code plus the details it declares, and "
        "the sentence is built when shown. The API carries the code and its details in a refusal "
        "(docs/api.md).",
        "",
        "In a sentence, `{name}` is replaced by the detail of that name, and a part in double square brackets "
        "is left out when a detail inside it is missing. Details marked *optional* may be absent; quotes are "
        f"clipped to {QUOTE_LENGTH} characters. Sizes, moments (UTC) and durations are shown in words.",
        "",
        "| Code | Outcomes | Details | Sentence |",
        "|---|---|---|---|",
    ]
    for reason in REASONS.values():
        outcomes = ", ".join(outcome.value for outcome in Outcome if reason.allows(outcome))
        details = ", ".join(
            f"`{detail.name}` ({detail.kind.value}{', optional' if detail.optional else ''})"
            for detail in reason.details
        ) or "none"
        lines.append(f"| `{reason.code}` | {outcomes} | {details} | {reason.sentence} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":  # pragma: no cover
    print(render_markdown(), end="")


__all__ = [
    "Detail",
    "Kind",
    "Outcome",
    "REASONS",
    "Reason",
    "UnknownReason",
    "codes_for",
    "get",
    "record",
    "render_markdown",
    "sentence",
    "sentence_problems",
    "template_fields",
]
