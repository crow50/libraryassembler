"""A refusal: something that was asked for and not done, with a reason from the closed list (spec rule 11).

Services raise ``Refusal`` when they decline, and the front that called them says so in its own way: a page flashes
the sentence, the API answers with problem details and the status below (``api/problems.py``), and later the MCP
server returns it as a tool error. The reason code and its details are the same everywhere; the sentence is built
from them when it is shown (``reasons.py``).

**A service refuses before it writes.** The request's database session is committed when a refusal has been
handled, so a half-made change would be kept. Check everything first, then change. The one thing a refusal may
leave behind on purpose is the count of a failed sign-in (``members/throttle.py``).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import reasons

#: The HTTP status a reason is refused with, for the API and for pages. A route that refuses with a reason that is not
#: here must say its status. Only reasons something can be refused with are listed; the rest are never an HTTP answer.
STATUS_FOR_REASON: Mapping[str, int] = {
    "api_key_revoked": 401,
    "api_key_expired": 401,
    "api_scope_too_small": 403,
    "api_switched_off": 503,
    "api_rate_limited": 429,
    "undo_admin_only": 403,
    "undo_file_changed": 409,
    "undo_place_taken": 409,
    "role_admin_only": 403,
    "member_last_admin": 409,
    "member_name_taken": 409,
    "member_not_removed": 409,
    "member_name_invalid": 400,
    "setting_invalid": 400,
    "kind_not_set_up": 409,
    "root_not_absolute": 400,
    "root_missing": 400,
    "root_not_writable": 400,
    "root_no_hardlink": 400,
    "root_overlaps_other": 400,
    "password_too_short": 400,
    "password_too_common": 400,
    "password_current_wrong": 403,
    "setup_code_invalid": 403,
    "setup_closed": 409,
    "sign_in_refused": 401,
    "attempts_slowed": 429,
    "proxy_member_unknown": 403,
    "csrf_refused": 400,
    "api_key_missing": 401,
    "api_key_invalid": 401,
    "api_key_label_invalid": 400,
    "api_key_choice_invalid": 400,
    "media_not_found": 404,
    "media_title_invalid": 400,
    "media_kind_invalid": 400,
    "identifier_invalid": 400,
    "identifier_held": 409,
    "media_field_invalid": 400,
    "media_nothing_to_revert": 409,
    "series_name_invalid": 400,
    "series_not_found": 404,
    "series_position_invalid": 400,
    "series_not_linked": 409,
    "cover_invalid": 400,
    "cover_not_available": 409,
    "series_ids_disagree": 409,
    "lookup_empty": 400,
    "arrival_not_found": 404,
    "folder_not_found": 404,
    "folder_name_invalid": 400,
    "folder_not_creatable": 400,
    "history_filter_invalid": 400,
    "copy_not_found": 404,
    "undo_not_placed": 409,
    "connection_invalid": 400,
    "connection_not_found": 404,
    "connection_name_taken": 409,
    "connection_gone": 409,
    "connection_from_prowlarr": 409,
    "client_in_use": 409,
    "release_not_found": 404,
    "grab_already_in_progress": 409,
    "release_name_ambiguous": 409,
    "release_name_mismatch": 409,
    "release_wrong_kind": 409,
    "release_password_protected": 409,
    "release_size_implausible": 409,
    "release_format_not_listed": 409,
    "release_edition_not_met": 409,
    "release_on_blocklist": 409,
    "release_not_an_upgrade": 409,
    "grab_not_found": 404,
    "grab_not_cancellable": 409,
    "connection_has_history": 409,
    "blocklist_entry_not_found": 404,
    "blocklist_entry_removed": 409,
    "wantlist_empty": 400,
    "wantlist_too_big": 400,
    "wantlist_csv_unreadable": 400,
    "wantlist_csv_mapping": 400,
    "wantlist_not_found": 404,
    "wantlist_closed": 409,
    "wantlist_still_matching": 409,
    "wantlist_nothing_matched": 409,
    "follow_not_found": 404,
    "follow_exists": 409,
    "follow_unavailable": 409,
    "follow_mode_invalid": 400,
    "follow_ended": 409,
    "follow_entry_not_found": 404,
    "follow_entry_not_suggested": 409,
    "follow_nothing_to_backfill": 409,
    "series_not_listed": 404,
    "series_nothing_to_get": 409,
    "want_entry_not_found": 404,
    "want_entry_not_open": 409,
    "want_entry_no_candidate": 400,
    "want_entry_nothing_to_add": 400,
    "merge_admin_only": 403,
    "merge_same_media": 409,
    "merge_kind_differs": 409,
    "media_merged": 409,
    "delete_admin_only": 403,
    "delete_has_merged": 409,
    "delete_not_settled": 409,
    "grab_not_markable": 409,
    "review_item_not_found": 404,
    "review_item_resolved": 409,
    "review_candidate_invalid": 400,
    "review_wrong_kind": 409,
    "review_nothing_to_undo": 409,
    "bulk_job_not_found": 404,
    "bulk_job_not_ready": 409,
    "bulk_nothing_to_undo": 409,
    "backup_failed": 500,
    "opds_key_not_read_only": 401,
    "opds_name_differs": 401,
    "merge_not_merged": 409,
    "merge_undo_blocked": 409,
    "recycle_admin_only": 403,
    "recycle_copy_not_organized": 409,
    "recycle_file_missing": 409,
    "recycle_not_found": 404,
    "recycle_not_restorable": 409,
    "restore_place_taken": 409,
    "restore_file_changed": 409,
    "part_not_found": 404,
    "upload_nothing": 400,
    "upload_no_parts": 400,
    "upload_too_many_files": 413,
    "upload_file_too_big": 413,
    "upload_format_not_listed": 400,
    "upload_name_invalid": 400,
    "media_no_isbn": 409,
    "metadata_providers_off": 409,
}


class Refusal(Exception):
    """Decline to do something, with a reason from the closed list.

    An unknown code, a detail the reason does not declare or a missing one fails here, where it is written, and not
    when somebody reads the refusal.
    """

    def __init__(self, code: str, details: Mapping[str, Any] | None = None, *, status: int | None = None) -> None:
        reason = reasons.get(code)
        self.code = code
        self.details = reason.prepare(details)
        self.detail = reason.say(self.details)
        self.status = status if status is not None else STATUS_FOR_REASON.get(code)
        if self.status is None:
            raise ValueError(f"reason {code!r} has no HTTP status in STATUS_FOR_REASON; pass status=")
        super().__init__(self.detail)


__all__ = ["Refusal", "STATUS_FOR_REASON"]
