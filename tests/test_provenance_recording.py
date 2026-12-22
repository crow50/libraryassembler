"""The one recording API for the provenance spine (#82, ADR 0003, ADR 0006, ADR 0009, spec 4.3).

Each test records through ``provenance.recording`` and reads what was written back from a fresh session, because
that is what History does. The ticket's two: a move (with its journal), a settings change and a metadata edit each
produce an activity with an agent and an outcome; and a secret setting's change stores no value.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import reasons
from libraryassembler.database import Base, get_session_factory
from libraryassembler.provenance import Activity, Agent, Derivation, Entity, JournalEntry, Usage, recording
from libraryassembler.provenance.recording import Actor, Cause, Journal, NewEntity
from libraryassembler.provenance.vocabulary import (
    ActivityKind,
    ActivityOutcome,
    AgentKind,
    EntityKind,
    JournalMethod,
    Through,
)
from sqlalchemy import select, text

NOW = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
SAM = Actor.member(1, "Sam")
SAM_THROUGH_KEY = Actor.member_through_key(1, "Sam", "AbCd1234", "agent-laptop")
SCHEDULER = Actor.library("scheduler")
A_KEY = "la_" + "AbCd1234" + "_" + "x" * 43


@pytest.fixture
def migrated(make_app):
    from libraryassembler.database import init_db

    app = make_app("recording")
    with app.app_context():
        init_db()
    return app


@pytest.fixture
def session(migrated):
    session = get_session_factory(migrated)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def reader(migrated):
    """A session that sees only what has been committed."""
    session = get_session_factory(migrated)()
    yield session
    session.close()


def everything_stored(session) -> str:
    """Every cell of every table, as one string: what a leak would have to hide in."""
    parts = []
    for table in Base.metadata.sorted_tables:
        for row in session.execute(select(table)):
            parts.append(json.dumps([str(value) for value in row]))
    return "\n".join(parts)


def roles_of(activity: Activity) -> dict[str, Agent]:
    return {association.role: association.agent for association in activity.associations}


# --- a move, with its journal ------------------------------------------------------------------------------------


def journal() -> Journal:
    return Journal(
        source_path="/downloads/complete/Dune.epub",
        destination_path="/books/Frank Herbert/Dune/Dune - Frank Herbert.epub",
        method=JournalMethod.RENAME,
        expected_size=1_234_567,
        content_hash="e" * 64,
    )


def test_a_move_is_recorded_before_it_is_made_with_its_journal_pending(session, reader):
    copy = Entity(kind=EntityKind.COPY, subject_id="42", created_at=NOW)
    session.add(copy)
    session.flush()

    move = recording.start_move(session, Actor.library("importer"), through=Through.BACKGROUND, journal=journal(),
                                used=[copy], now=NOW)
    session.commit()

    read = reader.get(Activity, move.id)
    assert (read.kind, read.outcome, read.through, read.ended_at) == ("move", "pending", "background", None)
    assert roles_of(read)["responsible"].name == "importer"
    assert read.journal.state == "intended"
    assert (read.journal.source_path, read.journal.method, read.journal.expected_size) == (
        "/downloads/complete/Dune.epub", "rename", 1_234_567)
    assert [entity.subject_id for entity in read.used] == ["42"]


def test_a_move_that_succeeds_marks_its_journal_done_and_has_an_outcome(session, reader):
    move = recording.start_move(session, SAM, through=Through.WEB, journal=journal(), now=NOW)

    recording.finish(session, move, ActivityOutcome.SUCCEEDED, now=NOW + timedelta(seconds=2))
    session.commit()

    read = reader.get(Activity, move.id)
    assert (read.outcome, read.ended_at, read.journal.state) == ("succeeded", NOW + timedelta(seconds=2), "done")
    assert roles_of(read)["responsible"].name == "Sam"


def test_a_move_that_fails_marks_its_journal_failed_and_keeps_the_reason(session, reader):
    move = recording.start_move(session, Actor.library("importer"), through=Through.BACKGROUND, journal=journal())

    recording.finish(session, move, ActivityOutcome.FAILED,
                     cause=Cause("ingest_retries_used_up", reasons.Outcome.INGESTION_ITEM_FAILED,
                                 {"attempts": 3, "error": "disk full"}))
    session.commit()

    read = reader.get(Activity, move.id)
    assert (read.outcome, read.journal.state, read.reason_code) == ("failed", "failed", "ingest_retries_used_up")
    assert reasons.sentence(read.reason_code, read.reason_details).startswith("Organizing failed 3 times")


def test_an_activity_ends_once(session):
    move = recording.start_move(session, SAM, through=Through.WEB, journal=journal())
    recording.finish(session, move, ActivityOutcome.SUCCEEDED)

    with pytest.raises(ValueError, match="already ended"):
        recording.finish(session, move, ActivityOutcome.FAILED)


def test_an_activity_cannot_end_as_pending(session):
    move = recording.start_move(session, SAM, through=Through.WEB, journal=journal())

    with pytest.raises(ValueError, match="not pending"):
        recording.finish(session, move, ActivityOutcome.PENDING)


# --- a settings change --------------------------------------------------------------------------------------------


def test_a_settings_change_records_who_when_and_old_to_new(session, reader):
    activity, entity = recording.record_settings_change(
        session, SAM, through=Through.WEB, setting="retention_days", old=14, new=30, now=NOW)
    session.commit()

    read = reader.get(Activity, activity.id)
    assert (read.kind, read.outcome, read.through, read.started_at) == ("settings_change", "succeeded", "web", NOW)
    assert roles_of(read)["responsible"].name == "Sam"
    [setting] = read.generated
    assert (setting.kind, setting.subject_id) == ("setting", "retention_days")
    assert setting.attributes == {"setting": "retention_days", "old": 14, "new": 30}


def test_a_secret_settings_change_stores_no_value(session, reader):
    old_secret, new_secret = "hunter2-old-token", "hunter2-new-token"

    activity, entity = recording.record_settings_change(
        session, SAM, through=Through.WEB, setting="hardcover_token", old=old_secret, new=new_secret, secret=True,
        now=NOW)
    session.commit()

    stored = everything_stored(reader)
    assert old_secret not in stored
    assert new_secret not in stored
    assert "hunter2" not in stored
    read = reader.get(Activity, activity.id)
    assert read.generated[0].attributes == {"setting": "hardcover_token", "redacted": True}
    assert read.started_at == NOW  # "changed by Sam at T" is all History has


def test_a_secret_does_not_hide_in_a_plain_settings_change_either(session):
    with pytest.raises(ValueError, match="API key"):
        recording.record_settings_change(session, SAM, through=Through.WEB, setting="note", old="x", new=A_KEY)


# --- a metadata edit ----------------------------------------------------------------------------------------------


def test_a_metadata_edit_keeps_the_old_value_and_derives_the_new_one_from_it(session, reader):
    fetch, [old] = recording.record(
        session, ActivityKind.METADATA_FETCH, SCHEDULER, through=Through.BACKGROUND, outcome=ActivityOutcome.SUCCEEDED,
        services=[recording.service("Audnexus")],
        generated=[NewEntity(EntityKind.FIELD_VALUE, "media:3", {"field": "title", "value": "Dune Messiah"},
                             attributed_to=[recording.service("Audnexus")])],
        now=NOW)

    edit, new = recording.record_metadata_edit(session, SAM, through=Through.WEB, media_id=3, field_name="title",
                                               value="Dune: Messiah", previous=old, now=NOW + timedelta(days=1))
    session.commit()

    read = reader.get(Entity, new.id)
    assert read.attributes == {"field": "title", "value": "Dune: Messiah"}
    assert [entity.attributes["value"] for entity in read.derived_from] == ["Dune Messiah"]
    assert read.generated_by.kind == "metadata_edit"
    assert read.generated_by.outcome == "succeeded"
    assert roles_of(read.generated_by)["responsible"].name == "Sam"
    assert [entity.id for entity in read.generated_by.used] == [old.id]
    previous = reader.get(Entity, old.id)  # the superseded value is kept, and still says where it came from
    assert previous.attributes["value"] == "Dune Messiah"
    assert [agent.name for agent in previous.attributed_to] == ["Audnexus"]
    assert roles_of(previous.generated_by)["service"].name == "Audnexus"


def test_a_first_edit_with_nothing_before_it_derives_from_nothing(session):
    _, entity = recording.record_metadata_edit(session, SAM, through=Through.WEB, media_id=3, field_name="title",
                                               value="Dune")

    assert session.scalars(select(Derivation)).all() == []
    assert entity.generated_by.used == []


# --- through an API key -------------------------------------------------------------------------------------------


def test_what_a_key_does_is_the_members_with_the_key_as_a_delegate_and_never_the_key(session, reader):
    activity, _ = recording.record_metadata_edit(session, SAM_THROUGH_KEY, through=Through.API, media_id=3,
                                                 field_name="title", value="Dune", now=NOW)
    session.commit()

    read = reader.get(Activity, activity.id)
    roles = roles_of(read)
    assert read.through == "api"
    assert roles["responsible"].name == "Sam"
    assert (roles["delegate"].kind, roles["delegate"].name, roles["delegate"].reference) == (
        "api_key", "agent-laptop", "AbCd1234")
    assert roles["delegate"].acted_on_behalf_of.name == "Sam"
    assert "la_" not in everything_stored(reader)


def test_the_same_key_and_member_are_the_same_agents_every_time(session):
    for index in range(3):
        recording.record_metadata_edit(session, SAM_THROUGH_KEY, through=Through.MCP, media_id=index,
                                       field_name="title", value=str(index))

    assert len(session.scalars(select(Agent).where(Agent.kind == "api_key")).all()) == 1
    assert len(session.scalars(select(Agent).where(Agent.kind == "member")).all()) == 1
    assert len(session.scalars(select(Activity)).all()) == 3


def test_a_key_acts_for_one_member_only(session):
    recording.record_metadata_edit(session, SAM_THROUGH_KEY, through=Through.API, media_id=1, field_name="t", value="x")
    someone_elses = Actor.member_through_key(2, "Casey", "AbCd1234", "agent-laptop")

    with pytest.raises(ValueError, match="another member"):
        recording.record_metadata_edit(session, someone_elses, through=Through.API, media_id=1, field_name="t",
                                       value="y")


def test_a_library_actor_cannot_be_given_a_key(session):
    actor = Actor(recording.Who(AgentKind.LIBRARY, "scheduler", "scheduler"), recording.ApiKey("AbCd1234", "x"))

    with pytest.raises(ValueError, match="on behalf of a member"):
        recording.start(session, ActivityKind.GRAB, actor, through=Through.BACKGROUND)


# --- background work and services ---------------------------------------------------------------------------------


def test_background_work_is_credited_to_the_library_by_component_and_names_the_service(session, reader):
    activity, _ = recording.record(
        session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND, outcome=ActivityOutcome.FAILED,
        cause=Cause("grab_stalled", reasons.Outcome.GRAB_FAILED, {"timeout": 86400}),
        services=[recording.service("qBittorrent")], now=NOW)
    session.commit()

    read = reader.get(Activity, activity.id)
    roles = roles_of(read)
    assert (roles["responsible"].kind, roles["responsible"].name) == ("library", "scheduler")
    assert (roles["service"].kind, roles["service"].name) == ("service", "qBittorrent")
    assert (read.through, read.outcome, read.reason_code) == ("background", "failed", "grab_stalled")


# --- a removed member stays as a name -----------------------------------------------------------------------------


def test_a_removed_member_stays_in_history_under_the_name_they_had(session, reader):
    activity, _ = recording.record_settings_change(session, Actor.member(7, "Casey"), through=Through.WEB,
                                                   setting="retention_days", old=14, new=30)
    session.commit()

    # Members are removed in slice 1; the spine keeps its agent row, and recording again never renames it.
    recording.ensure_agent(session, recording.Who(AgentKind.MEMBER, "7", "Casey (renamed)"))
    session.commit()

    assert roles_of(reader.get(Activity, activity.id))["responsible"].name == "Casey"
    assert reader.scalars(select(Agent.name).where(Agent.reference == "7")).all() == ["Casey"]


# --- the reason is checked against the closed list ----------------------------------------------------------------


def test_a_reason_not_on_the_list_is_refused(session):
    with pytest.raises(reasons.UnknownReason):
        recording.record(session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND,
                         outcome=ActivityOutcome.FAILED, cause=Cause("made_up", reasons.Outcome.GRAB_FAILED))


def test_a_reason_for_the_wrong_kind_of_outcome_is_refused(session):
    with pytest.raises(ValueError, match="may not be used"):
        recording.record(session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND,
                         outcome=ActivityOutcome.FAILED,
                         cause=Cause("grab_stalled", reasons.Outcome.NEEDS_ATTENTION, {"timeout": 1}))


def test_reason_details_must_be_the_ones_the_reason_declares(session):
    with pytest.raises(ValueError, match="needs the detail"):
        recording.record(session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND,
                         outcome=ActivityOutcome.FAILED, cause=Cause("grab_stalled", reasons.Outcome.GRAB_FAILED))


def test_a_clients_long_message_is_kept_as_a_length_limited_quote(session):
    activity, _ = recording.record(
        session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND, outcome=ActivityOutcome.FAILED,
        cause=Cause("grab_client_refused", reasons.Outcome.GRAB_FAILED,
                    {"client": "SABnzbd", "client_message": "x" * 900}))

    assert len(activity.reason_details["client_message"]) == reasons.QUOTE_LENGTH


def test_a_reason_detail_that_is_a_key_is_refused(session):
    with pytest.raises(ValueError, match="API key"):
        recording.record(session, ActivityKind.GRAB, SCHEDULER, through=Through.BACKGROUND,
                         outcome=ActivityOutcome.FAILED,
                         cause=Cause("grab_client_refused", reasons.Outcome.GRAB_FAILED,
                                     {"client": "SABnzbd", "client_message": f"bad key {A_KEY}"}))


# --- secrets are refused ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["password", "api_key", "apikey", "Authorization", "hardcover_token", "secret",
                                  "private-key", "credentials"])
def test_a_field_named_like_a_secret_is_refused_in_what_an_activity_generates(session, name):
    with pytest.raises(ValueError, match="looks like a secret"):
        recording.record(session, ActivityKind.METADATA_FETCH, SCHEDULER, through=Through.BACKGROUND,
                         outcome=ActivityOutcome.SUCCEEDED,
                         generated=[NewEntity(EntityKind.RELEASE, "r1", {name: "whatever"})])


def test_a_key_hidden_in_a_nested_value_is_refused(session):
    with pytest.raises(ValueError, match="API key"):
        recording.record(session, ActivityKind.METADATA_FETCH, SCHEDULER, through=Through.BACKGROUND,
                         outcome=ActivityOutcome.SUCCEEDED,
                         generated=[NewEntity(EntityKind.RELEASE, "r1", {"raw": [{"headers": [f"x {A_KEY}"]}]})])


def test_ordinary_values_pass_the_secret_guard():
    recording.refuse_secrets({"field": "title", "value": "The Token of Lies", "nested": [1, "two", {"three": None}]})


def test_a_key_in_a_journal_path_is_refused(session):
    bad = Journal(f"/in/{A_KEY}", "/out/b", JournalMethod.RENAME, 1, "a" * 64)

    with pytest.raises(ValueError, match="API key"):
        recording.start_move(session, SAM, through=Through.WEB, journal=bad)


# --- the transaction ----------------------------------------------------------------------------------------------


def test_the_record_is_made_in_the_callers_transaction_and_rolls_back_with_it(migrated):
    with get_session_factory(migrated)() as writer:
        recording.record_settings_change(writer, SAM, through=Through.WEB, setting="x", old=1, new=2)
        writer.rollback()

    with get_session_factory(migrated)() as reader:
        assert reader.scalars(select(Activity)).all() == []
        assert reader.scalars(select(Agent)).all() == []


def test_nothing_is_committed_until_the_caller_commits(migrated, session):
    recording.record_settings_change(session, SAM, through=Through.WEB, setting="x", old=1, new=2)

    with get_session_factory(migrated)() as other:
        assert other.scalars(select(Activity)).all() == []
    session.commit()
    with get_session_factory(migrated)() as other:
        assert len(other.scalars(select(Activity)).all()) == 1


def test_every_activity_recorded_has_a_responsible_agent_a_way_and_an_outcome(session):
    recording.record_settings_change(session, SAM, through=Through.CLI, setting="a", old=1, new=2)
    recording.record_metadata_edit(session, SAM_THROUGH_KEY, through=Through.API, media_id=1, field_name="t", value="x")
    recording.start_move(session, SCHEDULER, through=Through.BACKGROUND, journal=journal())
    session.commit()

    for activity in session.scalars(select(Activity)):
        assert "responsible" in roles_of(activity)
        assert activity.through in {"web", "api", "mcp", "cli", "background"}
        assert activity.outcome in {"pending", "succeeded", "failed", "rejected", "refused"}


def test_nothing_records_to_the_spine_but_through_this_module():
    # The tables are written only here (and in the spine's own tests). A component that builds a spine row itself
    # has gone round the checks above, including the one that keeps secrets out.
    from pathlib import Path

    import libraryassembler

    root = Path(libraryassembler.__file__).resolve().parent
    offenders = []
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(("provenance/", "migrations/")):
            continue
        source = path.read_text(encoding="utf-8")
        if "provenance.models" in source or "from .provenance import" in source or "from ..provenance import" in source:
            if "recording" not in source:
                offenders.append(relative)

    assert offenders == []


def test_the_spine_tables_are_left_empty_by_reading(session):
    assert session.execute(text("SELECT count(*) FROM activity")).scalar_one() == 0
    assert session.scalars(select(JournalEntry)).all() == []
    assert session.scalars(select(Usage)).all() == []
