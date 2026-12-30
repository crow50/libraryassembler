"""The closed list of reasons (spec #69 section 7, rule 11).

The first group checks the list itself: every reason has a sentence, and no sentence uses a detail its reason does
not declare. The checker (``sentence_problems``) is tested on deliberately broken reasons so the group cannot pass
by looking at nothing. The rest pin what the spec decided and how a sentence is built.
"""
from __future__ import annotations

import re
from pathlib import Path
from datetime import datetime, timezone

import pytest
from libraryassembler import reasons
from libraryassembler.reasons import Detail, Kind, Outcome, Reason

DOCS = Path(__file__).resolve().parents[1] / "docs" / "reasons.md"


def _broken(sentence: str, details=(), code: str = "broken") -> Reason:
    return Reason(code, frozenset({Outcome.MANUAL}), tuple(details), sentence)


def _sample(detail: Detail):
    return {
        Kind.TEXT: "Sample",
        Kind.NUMBER: 3,
        Kind.SIZE: 1_500_000,
        Kind.DATE: "2026-12-21T09:30:00+00:00",
        Kind.DURATION: 900,
        Kind.LIST: ["epub", "mobi"],
    }[detail.kind]


def _sample_details(reason: Reason, *, optional: bool = True) -> dict:
    return {d.name: _sample(d) for d in reason.details if optional or not d.optional}


# --- every reason has a sentence, and uses only the details it declares -------------------------------------------


def test_every_reason_has_a_sentence():
    assert [code for code, reason in reasons.REASONS.items() if not reason.sentence.strip()] == []


def test_no_sentence_uses_a_detail_its_reason_does_not_declare():
    problems = [problem for reason in reasons.REASONS.values() for problem in reasons.sentence_problems(reason)]

    assert problems == []


def test_the_checker_catches_a_reason_with_no_sentence():
    assert reasons.sentence_problems(_broken("")) == ["broken: has no sentence"]
    assert reasons.sentence_problems(_broken("   ")) == ["broken: has no sentence"]


def test_the_checker_catches_a_sentence_that_uses_an_undeclared_detail():
    problems = reasons.sentence_problems(_broken("{client} said {message}.", [Detail("client")]))

    assert len(problems) == 1
    assert "{message}" in problems[0] and "does not declare" in problems[0]


@pytest.mark.parametrize("sentence", ["{a.b}", "{a[0]}", "{a!r}", "{a:>10}", "{}", "{0}"])
def test_the_checker_catches_a_placeholder_that_is_not_a_plain_detail_name(sentence):
    assert reasons.sentence_problems(_broken(sentence, [Detail("a")]))


def test_the_checker_catches_an_unbalanced_template():
    assert reasons.sentence_problems(_broken("a { b", [Detail("b")]))


def test_the_checker_catches_an_optional_detail_outside_a_clause():
    problems = reasons.sentence_problems(_broken("Said {note}.", [Detail("note", optional=True)]))

    assert any("outside a [[ ]] clause" in problem for problem in problems)


def test_the_checker_passes_an_optional_detail_inside_a_clause():
    assert reasons.sentence_problems(_broken("Done.[[ Said {note}.]]", [Detail("note", optional=True)])) == []


def test_every_sentence_reads_as_a_sentence_whatever_optional_details_are_given():
    for reason in reasons.REASONS.values():
        for optional in (True, False):
            text = reason.say(_sample_details(reason, optional=optional))
            assert text[0].isupper() or text[0] in "“", f"{reason.code}: {text!r}"
            assert text.endswith("."), f"{reason.code}: {text!r}"
            assert "{" not in text and "}" not in text and "[[" not in text, f"{reason.code}: {text!r}"
            assert "  " not in text, f"{reason.code}: {text!r}"


# --- the list is closed and matches the spec ----------------------------------------------------------------------

# Codes are stored on the spine forever. Changing this table is a deliberate act: never rename or reuse a code.
EXPECTED = {
    Outcome.RELEASE_REJECTED: [
        "release_name_ambiguous", "release_name_mismatch", "release_wrong_kind", "release_password_protected",
        "release_size_implausible", "release_format_not_listed", "release_edition_not_met", "release_on_blocklist",
        "release_not_an_upgrade",
    ],
    Outcome.GRAB_FAILED: [
        "grab_client_refused", "grab_usenet_failure", "grab_torrent_error", "grab_stalled",
        "grab_metadata_never_resolved", "grab_verification_mismatch",
    ],
    Outcome.BLOCKLISTED: [
        # Automatically, only for these five (spec 7); and by hand.
        "grab_usenet_failure", "grab_torrent_error", "grab_stalled", "grab_metadata_never_resolved",
        "grab_verification_mismatch", "manual_blocked_by_member",
    ],
    Outcome.NEEDS_ATTENTION: [
        "attention_retry_cap_reached", "attention_path_mapping_missing", "attention_ambiguous_recovery",
    ],
    Outcome.CONNECTION: [
        "connection_paused", "connection_off_authentication_failed", "connection_off_suspended",
        "connection_off_gone_from_prowlarr", "connection_off_failed_test_on_save", "connection_client_unreachable",
        "connection_completed_folder_unreachable", "connection_off_by_admin",
    ],
    Outcome.INGESTION_ITEM_FAILED: [
        "ingest_unreadable_or_corrupt", "ingest_unsupported_format", "ingest_destination_unworkable",
        "ingest_retries_used_up",
    ],
    Outcome.REFUSED_UNDO: ["undo_file_changed", "undo_place_taken", "undo_admin_only", "undo_not_placed"],
    Outcome.API: [
        "api_key_revoked", "api_key_expired", "api_scope_too_small", "api_switched_off", "api_rate_limited",
        "api_key_missing", "api_key_invalid", "attempts_slowed", "opds_key_not_read_only", "opds_name_differs",
    ],
    Outcome.ACCOUNT: [
        "backup_failed", "role_admin_only", "member_last_admin", "member_not_removed", "member_name_taken",
        "member_name_invalid",
        "password_too_short",
        "password_too_common", "password_current_wrong", "setup_code_invalid", "setup_closed", "sign_in_refused",
        "attempts_slowed", "proxy_member_unknown", "api_key_label_invalid", "api_key_choice_invalid",
        "setting_invalid", "kind_not_set_up", "root_not_absolute", "root_missing", "root_not_writable",
        "root_no_hardlink", "root_overlaps_other", "csrf_refused", "folder_not_found", "folder_name_invalid",
        "folder_not_creatable", "connection_invalid", "connection_not_found", "connection_name_taken",
        "connection_gone", "connection_from_prowlarr", "client_in_use", "connection_has_history",
    ],
    Outcome.MEDIA: ["media_not_found", "media_title_invalid", "media_kind_invalid", "identifier_invalid",
                    "identifier_held", "media_field_invalid", "media_nothing_to_revert",
                    "series_name_invalid", "series_not_found", "series_not_linked", "cover_not_available",
                    "series_position_invalid",
                    "series_ids_disagree",
                    "lookup_empty", "media_no_isbn", "metadata_providers_off", "part_not_found", "copy_not_found",
                    "history_filter_invalid", "recycle_admin_only", "recycle_copy_not_organized",
                    "recycle_file_missing", "recycle_not_found", "recycle_not_restorable", "restore_place_taken",
                    "restore_file_changed", "wantlist_empty", "wantlist_too_big", "wantlist_csv_unreadable",
                    "wantlist_csv_mapping", "wantlist_not_found", "want_entry_unreadable",
                    "want_entry_providers_down", "want_entry_audiobook_needs_asin", "want_entry_isbn_on_audiobook",
                    "want_entry_asin_on_book", "want_entry_library_several", "wantlist_closed",
                    "wantlist_still_matching", "wantlist_nothing_matched", "series_not_listed",
                    "follow_not_found", "follow_exists", "follow_unavailable", "follow_mode_invalid",
                    "follow_ended", "follow_entry_not_found", "follow_entry_not_suggested",
                    "follow_nothing_to_backfill", "series_nothing_to_get", "want_entry_not_found",
                    "want_entry_not_open", "want_entry_no_candidate", "want_entry_nothing_to_add",
                    "release_not_found", "grab_already_in_progress", "grab_not_found",
                    "grab_not_cancellable", "grab_not_markable", "blocklist_entry_not_found", "blocklist_entry_removed",
                    "merge_admin_only",
                    "merge_same_media", "merge_kind_differs",
                    "media_merged", "merge_not_merged", "merge_undo_blocked", "delete_admin_only", "delete_has_merged",
                    "delete_not_settled", "review_item_not_found", "review_item_resolved",
                    "review_candidate_invalid", "review_wrong_kind", "review_nothing_to_undo", "bulk_job_not_found",
                    "bulk_job_not_ready", "bulk_nothing_to_undo"],
    Outcome.UPLOAD: ["cover_invalid", "upload_nothing", "upload_no_parts", "upload_too_many_files",
                     "upload_file_too_big", "upload_format_not_listed", "upload_name_invalid", "arrival_not_found"],
    Outcome.IN_REVIEW: ["review_exact_duplicate", "review_ambiguous_split", "review_weak_evidence",
                        "review_bundle_unknown_book", "review_near_match", "review_grab_mismatch",
                        "review_conflicting_identifiers",
                        "review_name_collision", "review_undone", "review_held_media"],
    Outcome.MANUAL: ["manual_blocked_by_member", "manual_block_removed", "manual_forced_pick"],
}


@pytest.mark.parametrize("outcome", list(Outcome))
def test_each_outcome_may_use_exactly_the_reasons_the_spec_lists(outcome):
    assert sorted(reasons.codes_for(outcome)) == sorted(EXPECTED[outcome])


def test_every_outcome_is_covered_by_the_table_above():
    assert set(EXPECTED) == set(Outcome)


def test_the_list_holds_exactly_those_codes_and_no_others():
    listed = {code for codes in EXPECTED.values() for code in codes}

    assert set(reasons.REASONS) == listed
    assert len(reasons.REASONS) == len(list(reasons.REASONS)), "a code is listed twice"


def test_needs_attention_has_exactly_the_three_reasons_of_the_spec():
    assert len(reasons.codes_for(Outcome.NEEDS_ATTENTION)) == 3


def test_the_api_reasons_name_every_refusal_of_adr_0009_and_the_rate_limit_of_docs_api():
    api = set(reasons.codes_for(Outcome.API))

    assert {"api_key_revoked", "api_key_expired", "api_scope_too_small", "api_switched_off", "api_rate_limited"} <= api


def test_a_setup_problem_never_blocklists():
    # Spec 4.6: a refused add (a configuration reason) is a failed grab but not a blocklist reason.
    assert not reasons.REASONS["grab_client_refused"].allows(Outcome.BLOCKLISTED)
    assert "attention_path_mapping_missing" not in reasons.codes_for(Outcome.BLOCKLISTED)
    assert "connection_client_unreachable" not in reasons.codes_for(Outcome.BLOCKLISTED)


def test_every_code_is_a_stable_lowercase_name():
    for code in reasons.REASONS:
        assert re.fullmatch(r"[a-z]+(_[a-z]+)+", code), code


def test_every_reason_names_at_least_one_outcome_and_unique_details():
    for reason in reasons.REASONS.values():
        assert reason.outcomes, reason.code
        names = [detail.name for detail in reason.details]
        assert len(names) == len(set(names)), reason.code


def test_a_code_outside_the_list_is_refused():
    with pytest.raises(reasons.UnknownReason, match="not a reason code"):
        reasons.get("made_up_code")
    with pytest.raises(reasons.UnknownReason):
        reasons.sentence("made_up_code")


# --- recording a reason -------------------------------------------------------------------------------------------


def test_a_reason_is_recorded_only_for_an_outcome_that_may_use_it():
    assert reasons.record("grab_stalled", Outcome.GRAB_FAILED, {"timeout": 86400}) == {"timeout": 86400}
    assert reasons.record("grab_stalled", Outcome.BLOCKLISTED, {"timeout": 86400}) == {"timeout": 86400}

    with pytest.raises(ValueError, match="may not be used for needs_attention"):
        reasons.record("grab_stalled", Outcome.NEEDS_ATTENTION, {"timeout": 86400})


def test_a_reason_is_recorded_only_with_the_details_it_declares():
    with pytest.raises(ValueError, match="does not declare the detail.*colour"):
        reasons.record("grab_stalled", Outcome.GRAB_FAILED, {"timeout": 1, "colour": "red"})
    with pytest.raises(ValueError, match="needs the detail.*timeout"):
        reasons.record("grab_stalled", Outcome.GRAB_FAILED, {})


def test_a_reason_without_details_takes_none():
    assert reasons.record("api_switched_off", Outcome.API) == {}
    with pytest.raises(ValueError):
        reasons.record("api_switched_off", Outcome.API, {"why": "because"})


def test_a_blank_optional_detail_is_not_recorded():
    recorded = reasons.record("manual_blocked_by_member", Outcome.MANUAL, {"member": "Sam", "note": "  "})

    assert recorded == {"member": "Sam"}


def test_a_blank_required_detail_counts_as_missing():
    with pytest.raises(ValueError, match="needs the detail.*member"):
        reasons.record("manual_block_removed", Outcome.MANUAL, {"member": ""})


def test_a_clients_own_message_is_kept_as_a_length_limited_quote():
    recorded = reasons.record("grab_usenet_failure", Outcome.GRAB_FAILED,
                              {"client": "SABnzbd", "client_message": "x" * 500})

    assert len(recorded["client_message"]) == reasons.QUOTE_LENGTH
    assert recorded["client_message"].endswith("…")
    short = reasons.record("grab_usenet_failure", Outcome.GRAB_FAILED, {"client": "SABnzbd", "client_message": "ok"})
    assert short["client_message"] == "ok"


# --- how sentences read -------------------------------------------------------------------------------------------


def test_a_sentence_is_built_from_the_recorded_details():
    text = reasons.sentence("attention_path_mapping_missing", {"client": "qBittorrent", "path": "/downloads/book"})

    assert text == ("qBittorrent finished a download at “/downloads/book”, which no path mapping covers. "
                    "Add one and the library carries on.")


def test_an_optional_part_appears_only_when_its_detail_is_given():
    with_quote = reasons.sentence("grab_client_refused", {"client": "SABnzbd", "client_message": "Out of disk"})
    without = reasons.sentence("grab_client_refused", {"client": "SABnzbd"})

    assert with_quote == "SABnzbd refused to add the release. It said: “Out of disk”."
    assert without == "SABnzbd refused to add the release."


def test_a_long_quote_is_clipped_when_the_sentence_is_built():
    text = reasons.sentence("connection_client_unreachable", {"connection": "SABnzbd", "error": "e" * 1000})

    quote = re.search(r"“(.*)”", text).group(1)
    assert len(quote) == reasons.QUOTE_LENGTH
    assert quote.endswith("…")


@pytest.mark.parametrize(
    "size, shown",
    [(0, "0 bytes"), (999, "999 bytes"), (1_000, "1.0 KB"), (1_500_000, "1.5 MB"), (2_345_000_000, "2.3 GB"),
     (5_000_000_000_000, "5000.0 GB")],
)
def test_sizes_read_in_words(size, shown):
    text = reasons.sentence("release_size_implausible", {"size": size, "min_size": 1, "max_size": 2})

    assert text.startswith(f"The release is {shown},")


@pytest.mark.parametrize(
    "seconds, shown",
    [(1, "1 second"), (90, "90 seconds"), (60, "1 minute"), (900, "15 minutes"), (3600, "1 hour"),
     (21600, "6 hours"), (86400, "1 day"), (172800, "2 days"), (5400, "90 minutes")],
)
def test_durations_read_in_words(seconds, shown):
    text = reasons.sentence("grab_stalled", {"timeout": seconds})

    assert f"no progress for {shown}," in text


@pytest.mark.parametrize(
    "moment",
    [
        "2026-12-21T09:30:00+00:00",
        "2026-12-21T09:30:00Z",
        "2026-12-21T11:30:00+02:00",
        datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc),
        "2026-12-21T09:30:00",
    ],
)
def test_moments_read_in_utc(moment):
    text = reasons.sentence("api_key_revoked", {"key_id": "AbCd1234", "revoked_at": moment})

    assert text == "The API key AbCd1234 was revoked on 2026-12-21 09:30 UTC."


def test_a_list_reads_joined_by_commas():
    details = {"value": "cbz", "kind": "book", "expected": ["epub", "azw3", "mobi", "pdf"]}
    text = reasons.sentence("release_format_not_listed", details)

    assert text == "The release is cbz, which is not on the book format list (epub, azw3, mobi, pdf)."


def test_a_detail_with_braces_does_not_break_the_sentence():
    text = reasons.sentence("ingest_destination_unworkable", {"path": "/in/{weird}", "problem": "name {too} long"})

    assert text == "No workable destination was found for “/in/{weird}”: name {too} long."


# --- the document -------------------------------------------------------------------------------------------------


def test_the_reasons_document_is_the_list_as_it_stands():
    assert DOCS.read_text(encoding="utf-8") == reasons.render_markdown(), (
        "docs/reasons.md is out of step: run  python -m libraryassembler.reasons > docs/reasons.md"
    )


def test_the_reasons_document_has_a_row_for_every_code():
    text = reasons.render_markdown()

    for code in reasons.REASONS:
        assert f"| `{code}` |" in text
