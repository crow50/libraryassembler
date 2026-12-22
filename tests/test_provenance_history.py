"""History: the reads over recorded activities (#83, ADR 0003, spec 4.3).

Each test records through ``provenance.recording`` and reads through ``provenance.history``, the way a page will.
Every read has a test over activities, including one made through an API key.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import reasons
from libraryassembler.api.problems import InvalidRequest
from libraryassembler.api.schemas import PageParams
from libraryassembler.database import get_session_factory
from libraryassembler.provenance import history, recording
from libraryassembler.provenance.recording import Actor, Cause, Journal, NewEntity
from libraryassembler.provenance.vocabulary import (
    ActivityKind,
    ActivityOutcome,
    EntityKind,
    JournalMethod,
    Through,
)

T0 = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
SAM = Actor.member(1, "Sam")
CASEY = Actor.member(2, "Casey")
SAM_KEY = Actor.member_through_key(1, "Sam", "AbCd1234", "agent-laptop")
IMPORTER = Actor.library("importer")
SCHEDULER = Actor.library("scheduler")
AUDNEXUS = recording.service("Audnexus")
OPEN_LIBRARY = recording.service("Open Library")


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


@pytest.fixture
def session(make_app):
    from libraryassembler.database import init_db

    app = make_app("history")
    with app.app_context():
        init_db()
    session = get_session_factory(app)()
    yield session
    session.rollback()
    session.close()


def fetch_title(session, media, value, minutes, service=AUDNEXUS):
    """A provider's value for a title, recorded by the scheduler."""
    _, [entity] = recording.record(
        session, ActivityKind.METADATA_FETCH, SCHEDULER, through=Through.BACKGROUND,
        outcome=ActivityOutcome.SUCCEEDED, services=[service], now=at(minutes),
        generated=[NewEntity(EntityKind.FIELD_VALUE, f"media:{media}", {"field": "title", "value": value},
                             attributed_to=[service])])
    return entity


# --- what happened to a media -------------------------------------------------------------------------------------


@pytest.fixture
def dune(session):
    """Media 3: identified by the importer, fetched from Audnexus, edited by Sam, then edited through his key."""
    _, [media] = recording.record(session, ActivityKind.IDENTIFICATION, IMPORTER, through=Through.BACKGROUND,
                                  outcome=ActivityOutcome.SUCCEEDED, now=at(0),
                                  generated=[NewEntity(EntityKind.MEDIA, "3")])
    fetched = fetch_title(session, 3, "Dune Messiah", 10)
    _, edited = recording.record_metadata_edit(session, SAM, through=Through.WEB, media_id=3, field_name="title",
                                               value="Dune: Messiah", previous=fetched, now=at(20))
    _, by_key = recording.record_metadata_edit(session, SAM_KEY, through=Through.API, media_id=3, field_name="title",
                                               value="Dune Messiah (Dune Chronicles 2)", previous=edited, now=at(30))
    # Something about another media, which must not show.
    recording.record_metadata_edit(session, CASEY, through=Through.WEB, media_id=4, field_name="title", value="Emma",
                                   now=at(25))
    session.commit()
    return {"media": media, "fetched": fetched, "edited": edited, "by_key": by_key}


def test_a_medias_history_is_newest_first_and_says_who_did_what(session, dune):
    page = history.media_history(session, 3)

    assert [(item.kind, item.by) for item in page.items] == [
        ("metadata_edit", "Sam, through key agent-laptop"),
        ("metadata_edit", "Sam"),
        ("metadata_fetch", "scheduler"),
        ("identification", "importer"),
    ]
    assert page.next_cursor is None


def test_an_activity_made_through_a_key_names_the_member_and_the_key_and_how(session, dune):
    newest = history.media_history(session, 3).items[0]

    assert newest.through == "api"
    assert newest.responsible.name == "Sam"
    assert (newest.key.kind, newest.key.name, newest.key.reference) == ("api_key", "agent-laptop", "AbCd1234")
    assert newest.by == "Sam, through key agent-laptop"
    assert newest.outcome == "succeeded"
    assert newest.started_at == at(30)


def test_background_work_is_credited_to_the_library_component_and_names_its_service(session, dune):
    fetch = [item for item in history.media_history(session, 3).items if item.kind == "metadata_fetch"][0]

    assert fetch.responsible.kind == "library"
    assert fetch.through == "background"
    assert [service.name for service in fetch.services] == ["Audnexus"]
    assert fetch.key is None


def test_another_medias_activities_are_not_in_this_ones_history(session, dune):
    names = {item.responsible.name for item in history.media_history(session, 4).items}

    assert names == {"Casey"}
    assert history.media_history(session, 99).items == []


def test_a_history_pages_by_cursor_newest_first_with_nothing_repeated_or_skipped(session, dune):
    seen, cursor = [], None
    while True:
        page = history.media_history(session, 3, PageParams(limit=3, cursor=cursor))
        seen += [item.activity_id for item in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break

    whole = [item.activity_id for item in history.media_history(session, 3).items]
    assert seen == whole
    assert len(set(seen)) == 4


def test_a_cursor_from_another_list_is_refused(session, dune):
    with pytest.raises(InvalidRequest):
        history.media_history(session, 3, PageParams(cursor="garbage"))


# --- what happened to a copy --------------------------------------------------------------------------------------


def test_a_copys_history_runs_from_arrival_through_a_move_to_its_undo(session):
    _, [copy] = recording.record(session, ActivityKind.ARRIVAL, IMPORTER, through=Through.BACKGROUND,
                                 outcome=ActivityOutcome.SUCCEEDED, now=at(0),
                                 generated=[NewEntity(EntityKind.COPY, "42")])
    move = recording.start_move(
        session, IMPORTER, through=Through.BACKGROUND, used=[copy], now=at(5),
        journal=Journal("/downloads/Dune.epub", "/books/Dune/Dune.epub", JournalMethod.RENAME, 10, "a" * 64))
    recording.finish(session, move, ActivityOutcome.SUCCEEDED, now=at(6))
    undo, _ = recording.record(session, ActivityKind.UNDO, SAM, through=Through.WEB,
                               outcome=ActivityOutcome.SUCCEEDED, used=[copy], now=at(60))
    move.invalidated_by = undo
    recording.record(session, ActivityKind.ARRIVAL, IMPORTER, through=Through.BACKGROUND,
                     outcome=ActivityOutcome.SUCCEEDED, now=at(1), generated=[NewEntity(EntityKind.COPY, "43")])
    session.commit()

    page = history.copy_history(session, 42)

    assert [(item.kind, item.by, item.outcome) for item in page.items] == [
        ("undo", "Sam", "succeeded"), ("move", "importer", "succeeded"), ("arrival", "importer", "succeeded")]


def test_a_move_not_yet_finished_reads_as_pending(session):
    _, [copy] = recording.record(session, ActivityKind.ARRIVAL, IMPORTER, through=Through.BACKGROUND,
                                 outcome=ActivityOutcome.SUCCEEDED, now=at(0),
                                 generated=[NewEntity(EntityKind.COPY, "42")])
    recording.start_move(session, IMPORTER, through=Through.BACKGROUND, used=[copy], now=at(5),
                         journal=Journal("/a", "/b", JournalMethod.COPY, 10, "a" * 64))

    first = history.copy_history(session, 42).items[0]

    assert (first.kind, first.outcome, first.ended_at) == ("move", "pending", None)


def test_a_copy_moved_by_a_program_through_a_key_says_so(session):
    _, [copy] = recording.record(session, ActivityKind.ARRIVAL, IMPORTER, through=Through.BACKGROUND,
                                 outcome=ActivityOutcome.SUCCEEDED, now=at(0),
                                 generated=[NewEntity(EntityKind.COPY, "42")])
    recording.record(session, ActivityKind.UNDO, SAM_KEY, through=Through.MCP, outcome=ActivityOutcome.REFUSED,
                     cause=Cause("undo_file_changed", reasons.Outcome.REFUSED_UNDO, {"path": "/books/Dune.epub"}),
                     used=[copy], now=at(9))

    item = history.copy_history(session, 42).items[0]

    assert (item.by, item.through, item.outcome) == ("Sam, through key agent-laptop", "mcp", "refused")
    assert item.reason == "The file at “/books/Dune.epub” has changed since it was moved, so the move was not undone."


# --- why a release was rejected or blocklisted --------------------------------------------------------------------


def test_a_releases_history_gives_each_reason_as_its_sentence(session):
    _, [release] = recording.record(
        session, ActivityKind.RELEASE_SEEN, SCHEDULER, through=Through.BACKGROUND, outcome=ActivityOutcome.SUCCEEDED,
        services=[recording.service("NZBgeek")], now=at(0),
        generated=[NewEntity(EntityKind.RELEASE, "nzbgeek:9f2", {"name": "Dune.2021.EPUB"})])
    recording.record(
        session, ActivityKind.RELEASE_REJECTED, SCHEDULER, through=Through.BACKGROUND,
        outcome=ActivityOutcome.REJECTED, used=[release], now=at(1),
        cause=Cause("release_format_not_listed", reasons.Outcome.RELEASE_REJECTED,
                    {"value": "cbz", "kind": "book", "expected": ["epub", "azw3"]}))
    recording.record(
        session, ActivityKind.RELEASE_BLOCKLISTED, SAM, through=Through.WEB, outcome=ActivityOutcome.SUCCEEDED,
        used=[release], now=at(2),
        cause=Cause("manual_blocked_by_member", reasons.Outcome.BLOCKLISTED, {"member": "Sam", "note": "wrong book"}))

    items = history.release_history(session, "nzbgeek:9f2").items

    assert [(item.kind, item.outcome, item.reason_code) for item in items] == [
        ("release_blocklisted", "succeeded", "manual_blocked_by_member"),
        ("release_rejected", "rejected", "release_format_not_listed"),
        ("release_seen", "succeeded", None),
    ]
    assert items[0].reason == "Sam blocked this release. Note: “wrong book”."
    assert items[1].reason == "The release is cbz, which is not on the book format list (epub, azw3)."
    assert items[2].reason is None
    assert [service.name for service in items[2].services] == ["NZBgeek"]


def test_a_blocklisting_made_by_the_library_credits_the_library(session):
    _, [release] = recording.record(
        session, ActivityKind.RELEASE_SEEN, SCHEDULER, through=Through.BACKGROUND, outcome=ActivityOutcome.SUCCEEDED,
        now=at(0), generated=[NewEntity(EntityKind.RELEASE, "r1")])
    recording.record(session, ActivityKind.RELEASE_BLOCKLISTED, SCHEDULER, through=Through.BACKGROUND,
                     outcome=ActivityOutcome.SUCCEEDED, used=[release], now=at(1),
                     cause=Cause("grab_stalled", reasons.Outcome.BLOCKLISTED, {"timeout": 86400}))

    item = history.release_history(session, "r1").items[0]

    assert (item.by, item.through) == ("scheduler", "background")
    assert item.reason == "The download made no progress for 1 day, the stall timeout, so it was removed."


# --- where a value came from --------------------------------------------------------------------------------------


def test_a_value_says_who_supplied_it_and_what_it_was_derived_from(session, dune):
    origin = history.field_origin(session, 3, "title")

    assert origin.current.value == "Dune Messiah (Dune Chronicles 2)"
    assert (origin.current.origin, origin.current.source.name, origin.current.through) == ("person", "Sam", "api")
    assert origin.current.key.name == "agent-laptop"
    assert [(step.value, step.origin, step.source.name) for step in origin.derived_from] == [
        ("Dune: Messiah", "person", "Sam"),
        ("Dune Messiah", "provider", "Audnexus"),
    ]
    assert origin.derived_from[0].key is None
    assert origin.derived_from[1].through == "background"


def test_a_value_a_provider_supplied_and_nobody_changed_comes_from_the_provider(session):
    fetch_title(session, 5, "Emma", 0, service=OPEN_LIBRARY)

    origin = history.field_origin(session, 5, "title")

    assert (origin.current.origin, origin.current.source.name, origin.derived_from) == (
        "provider", "Open Library", [])


def test_a_value_read_from_the_file_has_no_generating_activity_and_is_the_file(session):
    from libraryassembler.provenance import Entity

    session.add(Entity(kind=EntityKind.FIELD_VALUE.value, subject_id="media:6", created_at=at(0),
                       attributes={"field": "title", "value": "As the file says it"}))
    session.flush()

    origin = history.field_origin(session, 6, "title")

    assert (origin.current.origin, origin.current.source, origin.current.activity_id) == ("file", None, None)


def test_a_value_chosen_by_the_library_is_credited_to_the_library(session):
    recording.record(session, ActivityKind.TRUTH_DISCOVERY_RUN, SCHEDULER, through=Through.BACKGROUND,
                     outcome=ActivityOutcome.SUCCEEDED, now=at(0),
                     generated=[NewEntity(EntityKind.FIELD_VALUE, "media:7", {"field": "narrator", "value": "X"})])

    origin = history.field_origin(session, 7, "narrator")

    assert (origin.current.origin, origin.current.source.kind, origin.current.source.name) == (
        "library", "library", "scheduler")


def test_a_reverted_value_is_not_the_current_one(session, dune):
    undo, _ = recording.record(session, ActivityKind.UNDO, SAM, through=Through.WEB,
                               outcome=ActivityOutcome.SUCCEEDED, now=at(40))
    dune["by_key"].invalidated_by = undo
    session.flush()

    origin = history.field_origin(session, 3, "title")

    assert origin.current.value == "Dune: Messiah"
    assert [step.value for step in origin.derived_from] == ["Dune Messiah"]


def test_a_field_is_read_apart_from_its_siblings_and_from_other_media(session, dune):
    recording.record_metadata_edit(session, SAM, through=Through.WEB, media_id=3, field_name="narrator",
                                   value="Scott Brick", now=at(50))

    assert history.field_origin(session, 3, "narrator").current.value == "Scott Brick"
    assert history.field_origin(session, 3, "title").current.value.startswith("Dune Messiah (")
    assert history.field_origin(session, 4, "title").current.value == "Emma"
    assert history.field_origin(session, 3, "publisher") is None
    assert history.field_origin(session, 99, "title") is None


# --- the admin log ------------------------------------------------------------------------------------------------


@pytest.fixture
def busy_week(session):
    recording.record_settings_change(session, SAM, through=Through.WEB, setting="retention_days", old=14, new=30,
                                     now=at(0))
    recording.record_settings_change(session, CASEY, through=Through.WEB, setting="seed_goal", old=1, new=2,
                                     now=at(60))
    recording.record_metadata_edit(session, SAM_KEY, through=Through.API, media_id=1, field_name="title", value="A",
                                   now=at(120))
    recording.record_metadata_edit(session, CASEY, through=Through.WEB, media_id=2, field_name="title", value="B",
                                   now=at(180))
    recording.record(session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND,
                     outcome=ActivityOutcome.FAILED,
                     cause=Cause("grab_stalled", reasons.Outcome.GRAB_FAILED, {"timeout": 86400}), now=at(240))
    session.commit()


def kinds(page):
    return [(item.kind, item.by) for item in page.items]


def test_the_log_lists_everything_newest_first(session, busy_week):
    assert kinds(history.activity_log(session)) == [
        ("grab", "scheduler"),
        ("metadata_edit", "Casey"),
        ("metadata_edit", "Sam, through key agent-laptop"),
        ("settings_change", "Casey"),
        ("settings_change", "Sam"),
    ]


def test_the_log_filters_by_member_and_includes_what_their_keys_did(session, busy_week):
    assert kinds(history.activity_log(session, member=1)) == [
        ("metadata_edit", "Sam, through key agent-laptop"), ("settings_change", "Sam")]
    assert kinds(history.activity_log(session, member="2")) == [
        ("metadata_edit", "Casey"), ("settings_change", "Casey")]
    assert history.activity_log(session, member=99).items == []


def test_the_log_filters_by_kind_of_event(session, busy_week):
    assert [item.by for item in history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items] == [
        "Casey", "Sam"]
    assert [item.kind for item in history.activity_log(session, kind="grab").items] == ["grab"]


def test_a_failed_grab_in_the_log_carries_its_reason_sentence(session, busy_week):
    grab = history.activity_log(session, kind="grab").items[0]

    assert (grab.outcome, grab.reason_code) == ("failed", "grab_stalled")
    assert grab.reason.startswith("The download made no progress")


def test_the_log_filters_by_date_with_since_included_and_until_excluded(session, busy_week):
    page = history.activity_log(session, since=at(60), until=at(180))

    assert [item.started_at for item in page.items] == [at(120), at(60)]


def test_the_filters_combine(session, busy_week):
    page = history.activity_log(session, member=2, kind="metadata_edit", since=at(100))

    assert kinds(page) == [("metadata_edit", "Casey")]


def test_the_log_pages_by_cursor_even_when_activities_share_a_moment(session):
    for index in range(7):
        recording.record_settings_change(session, SAM, through=Through.CLI, setting=f"s{index}", old=0, new=1,
                                         now=at(5))
    session.commit()

    seen, cursor = [], None
    while True:
        page = history.activity_log(session, params=PageParams(limit=3, cursor=cursor))
        seen += [item.activity_id for item in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break

    assert len(seen) == len(set(seen)) == 7
    assert seen == sorted(seen, reverse=True)  # same moment: the newer row first


def test_an_unknown_kind_of_event_is_refused(session):
    with pytest.raises(ValueError):
        history.activity_log(session, kind="teleport")


def test_reading_history_writes_nothing(session, busy_week):
    from sqlalchemy import func, select

    from libraryassembler.provenance import Activity

    before = session.scalar(select(func.count()).select_from(Activity))

    history.activity_log(session)
    history.media_history(session, 1)
    history.field_origin(session, 1, "title")

    assert session.scalar(select(func.count()).select_from(Activity)) == before
    assert not session.new and not session.dirty
