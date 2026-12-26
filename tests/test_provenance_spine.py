"""The provenance spine's schema and its first migration (ADR 0003, ADR 0009, spec 4.3, #81).

The migration is tested up and down and against the models on whichever engine the suite is on (SQLite, or
PostgreSQL in CI). The rest records things through the models and reads them back in a fresh session, which is what
History will do.
"""
from __future__ import annotations

import warnings
from datetime import datetime, timedelta, timezone

import libraryassembler
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from libraryassembler import reasons
from libraryassembler.database import Base, UTCDateTime, get_engine, get_session_factory
from libraryassembler.provenance import (
    Activity,
    Agent,
    Association,
    Attribution,
    Derivation,
    Entity,
    JournalEntry,
    Usage,
)
from libraryassembler.provenance.vocabulary import (
    ActivityKind,
    ActivityOutcome,
    AgentKind,
    AssociationRole,
    EntityKind,
    JournalMethod,
    JournalState,
    Through,
)
from pathlib import Path
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

MIGRATIONS = Path(libraryassembler.__file__).resolve().parent / "migrations"
SPINE_TABLES = {"agent", "activity", "entity", "association", "usage", "derivation", "attribution", "journal_entry"}
NOW = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)


def _config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    return config


def _run(engine, action, target: str) -> None:
    config = _config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        action(config, target)


@pytest.fixture
def engine(make_app):
    return get_engine(make_app("spine-migration"))


@pytest.fixture
def migrated(make_app):
    """An app whose database is at the head, with the models' warnings turned into errors."""
    app = make_app("spine")
    with app.app_context():
        from libraryassembler.database import init_db

        init_db()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        yield app


@pytest.fixture
def session(migrated):
    session = get_session_factory(migrated)()
    yield session
    session.rollback()
    session.close()


def a_member(name: str = "Sam", reference: str = "1") -> Agent:
    return Agent(kind=AgentKind.MEMBER, reference=reference, name=name, created_at=NOW)


def an_activity(kind=ActivityKind.METADATA_EDIT, **fields) -> Activity:
    fields.setdefault("started_at", NOW)
    fields.setdefault("through", Through.WEB)
    return Activity(kind=kind, **fields)


# --- the migration ------------------------------------------------------------------------------------------------


def test_the_spine_is_the_first_migration_after_the_baseline():
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(_config())

    assert scripts.get_revision("0002").down_revision == "0001"
    assert len(scripts.get_heads()) == 1  # later revisions build on the spine; there is still one line of them


def test_the_migration_runs_up_creating_every_table(engine):
    _run(engine, command.upgrade, "head")

    assert SPINE_TABLES <= set(inspect(engine).get_table_names())


def test_the_migration_runs_down_and_leaves_only_the_baseline(engine):
    _run(engine, command.upgrade, "head")

    _run(engine, command.downgrade, "0001")

    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001"


def test_the_migration_runs_down_to_nothing_and_up_again(engine):
    _run(engine, command.upgrade, "head")
    _run(engine, command.downgrade, "base")
    assert SPINE_TABLES.isdisjoint(inspect(engine).get_table_names())

    _run(engine, command.upgrade, "head")

    assert SPINE_TABLES <= set(inspect(engine).get_table_names())


def test_the_migration_and_the_models_describe_the_same_schema(engine):
    _run(engine, command.upgrade, "head")

    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)

    assert differences == []


def test_every_constraint_has_a_name_from_the_convention(engine):
    _run(engine, command.upgrade, "head")
    inspector = inspect(engine)

    for table in SPINE_TABLES:
        assert inspector.get_pk_constraint(table)["name"] == f"pk_{table}"
        for foreign_key in inspector.get_foreign_keys(table):
            assert foreign_key["name"].startswith(f"fk_{table}_"), (table, foreign_key["name"])
        for unique in inspector.get_unique_constraints(table):
            assert unique["name"].startswith(f"uq_{table}_")


# --- the ticket's test: a software agent acting on behalf of a member ---------------------------------------------


def test_an_activity_by_a_software_agent_acting_on_behalf_of_a_member_reads_back_with_its_delegation(
    migrated, session
):
    member = a_member("Sam", "1")
    key = Agent(kind=AgentKind.API_KEY, reference="AbCd1234", name="agent-laptop", created_at=NOW,
                acted_on_behalf_of=member)
    edit = an_activity(through=Through.API, outcome=ActivityOutcome.SUCCEEDED, ended_at=NOW + timedelta(seconds=1))
    edit.associations = [
        Association(agent=member, role=AssociationRole.RESPONSIBLE),
        Association(agent=key, role=AssociationRole.DELEGATE),
    ]
    session.add(edit)
    session.commit()
    activity_id = edit.id
    session.close()

    with get_session_factory(migrated)() as reader:
        read = reader.get(Activity, activity_id)
        roles = {association.role: association.agent for association in read.associations}
        delegate = roles["delegate"]

        assert read.through == "api"
        assert roles["responsible"].name == "Sam"
        assert delegate.kind == "api_key"
        assert delegate.name == "agent-laptop"
        assert delegate.reference == "AbCd1234"
        assert delegate.acted_on_behalf_of.name == "Sam"
        assert delegate.acted_on_behalf_of is roles["responsible"]


def test_the_delegation_is_a_row_not_only_an_object(migrated, session):
    member = a_member()
    session.add(Agent(kind=AgentKind.API_KEY, reference="AbCd1234", name="agent-laptop", created_at=NOW,
                      acted_on_behalf_of=member))
    session.commit()

    row = session.execute(text(
        "SELECT k.name, m.name FROM agent k JOIN agent m ON k.acted_on_behalf_of_id = m.id WHERE k.kind = 'api_key'"
    )).one()

    assert tuple(row) == ("agent-laptop", "Sam")


def test_a_removed_member_stays_in_history_as_a_name(migrated, session):
    member = a_member("Casey", "7")
    edit = an_activity()
    edit.associations = [Association(agent=member, role=AssociationRole.RESPONSIBLE)]
    session.add(edit)
    session.commit()

    with pytest.raises(IntegrityError):  # nothing is deleted: the foreign key restricts
        session.delete(member)
        session.flush()
    session.rollback()

    assert session.scalars(select(Agent.name).where(Agent.reference == "7")).one() == "Casey"


# --- agents -------------------------------------------------------------------------------------------------------


def test_each_kind_of_agent_the_adrs_name_can_be_recorded(session):
    session.add_all([
        a_member(),
        Agent(kind=AgentKind.LIBRARY, reference="scheduler", name="scheduler", created_at=NOW),
        Agent(kind=AgentKind.SERVICE, reference="hardcover", name="Hardcover", created_at=NOW),
    ])
    session.commit()

    assert set(session.scalars(select(Agent.kind))) == {"member", "library", "service"}


def test_an_agent_kind_is_unique_by_its_reference(session):
    session.add_all([a_member("Sam", "1"), a_member("Sam again", "1")])

    with pytest.raises(IntegrityError):
        session.commit()


def test_the_same_reference_may_be_a_different_kind_of_agent(session):
    session.add_all([
        a_member("Sam", "hardcover"),
        Agent(kind=AgentKind.SERVICE, reference="hardcover", name="Hardcover", created_at=NOW),
    ])
    session.commit()


def test_only_an_api_keys_agent_acts_on_behalf_of_someone_the_database_says_so(session):
    member = a_member()
    session.add(member)
    session.flush()

    session.add(Agent(kind=AgentKind.LIBRARY, reference="follows", name="follows", created_at=NOW,
                      acted_on_behalf_of_id=member.id))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_an_api_keys_agent_must_act_on_behalf_of_someone_the_database_says_so(session):
    session.add(Agent(kind=AgentKind.API_KEY, reference="AbCd1234", name="orphan", created_at=NOW))

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_a_key_acts_on_behalf_of_a_member_not_of_another_key(session):
    member = a_member()
    key = Agent(kind=AgentKind.API_KEY, reference="AbCd1234", name="one", created_at=NOW, acted_on_behalf_of=member)

    with pytest.raises(ValueError, match="on behalf of a member"):
        Agent(kind=AgentKind.API_KEY, reference="EfGh5678", name="two", created_at=NOW, acted_on_behalf_of=key)


@pytest.mark.parametrize(
    "reference",
    [pytest.param("la_AbCd1234_" + "x" * 43, id="a-whole-key"), "short", "toolong123", "has space", ""],
)
def test_a_key_is_recorded_by_its_id_never_by_the_key(session, reference):
    member = a_member()
    session.add(Agent(kind=AgentKind.API_KEY, reference=reference, name="leaky", created_at=NOW,
                      acted_on_behalf_of=member))

    with pytest.raises(ValueError, match="8-character id"):
        session.flush()
    session.rollback()


def test_an_agent_is_never_its_own_delegate(session):
    member = a_member()
    session.add(member)
    session.flush()

    with pytest.raises(IntegrityError):
        session.execute(text(f"UPDATE agent SET acted_on_behalf_of_id = {member.id} WHERE id = {member.id}"))
    session.rollback()


# --- activities ---------------------------------------------------------------------------------------------------


def test_an_activity_records_its_kind_times_outcome_and_how_it_was_made(session):
    session.add(an_activity(ActivityKind.GRAB, outcome=ActivityOutcome.FAILED, through=Through.BACKGROUND,
                            ended_at=NOW + timedelta(minutes=2)))
    session.commit()
    session.expire_all()

    grab = session.scalars(select(Activity)).one()

    assert (grab.kind, grab.outcome, grab.through) == ("grab", "failed", "background")
    assert grab.started_at == NOW
    assert grab.ended_at == NOW + timedelta(minutes=2)


def test_every_way_an_activity_is_made_can_be_recorded(session):
    for through in Through:
        session.add(an_activity(through=through))
    session.commit()

    assert {row for row in session.scalars(select(Activity.through))} == {"web", "api", "mcp", "cli", "background"}


def test_an_activity_not_yet_ended_is_pending(session):
    session.add(an_activity(ActivityKind.MOVE))
    session.commit()

    move = session.scalars(select(Activity)).one()

    assert (move.outcome, move.ended_at) == ("pending", None)


def test_moments_come_back_aware_and_in_utc_on_every_engine(session):
    local = datetime(2026, 12, 21, 11, 30, tzinfo=timezone(timedelta(hours=2)))
    session.add(an_activity(started_at=local))
    session.commit()
    session.expire_all()

    started = session.scalars(select(Activity.started_at)).one()

    assert started.tzinfo is not None
    assert started == NOW
    assert started.utcoffset() == timedelta(0)


def test_a_moment_without_a_time_zone_is_refused():
    with pytest.raises(ValueError, match="time zone"):
        UTCDateTime().process_bind_param(datetime(2026, 12, 21, 9, 30), None)


def test_an_activity_cannot_end_before_it_starts(session):
    session.add(an_activity(ended_at=NOW - timedelta(seconds=1)))

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_a_reason_is_a_code_from_the_closed_list_with_its_details(session):
    details = reasons.record("grab_stalled", reasons.Outcome.GRAB_FAILED, {"timeout": 86400})
    session.add(an_activity(ActivityKind.GRAB, outcome=ActivityOutcome.FAILED, reason_code="grab_stalled",
                            reason_details=details))
    session.commit()
    session.expire_all()

    grab = session.scalars(select(Activity)).one()

    assert (grab.reason_code, grab.reason_details) == ("grab_stalled", {"timeout": 86400})
    assert reasons.sentence(grab.reason_code, grab.reason_details).startswith("The download made no progress")


def test_a_code_that_is_not_on_the_list_is_refused():
    with pytest.raises(reasons.UnknownReason):
        an_activity(reason_code="made_up_code")


def test_details_without_a_reason_are_refused_by_the_database(session):
    session.add(an_activity(reason_details={"orphan": 1}))

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


@pytest.mark.parametrize("field, value", [("kind", "teleport"), ("outcome", "maybe"), ("through", "telepathy")])
def test_a_kind_outcome_or_way_outside_the_closed_sets_is_refused(field, value):
    with pytest.raises(ValueError, match="closed"):
        an_activity(**{field: value})


def test_an_undo_invalidates_the_activity_it_reverts(session):
    edit = an_activity(outcome=ActivityOutcome.SUCCEEDED)
    undo = an_activity(ActivityKind.UNDO, outcome=ActivityOutcome.SUCCEEDED, started_at=NOW + timedelta(hours=1))
    edit.invalidated_by = undo
    session.add_all([edit, undo])
    session.commit()
    session.expire_all()

    reverted = session.scalars(select(Activity).where(Activity.kind == "metadata_edit")).one()

    assert reverted.invalidated_by.kind == "undo"
    assert reverted.invalidated_by.invalidated_by is None


def test_an_activity_is_never_its_own_undo(session):
    edit = an_activity()
    session.add(edit)
    session.flush()

    with pytest.raises(IntegrityError):
        session.execute(text(f"UPDATE activity SET invalidated_by_id = {edit.id} WHERE id = {edit.id}"))
    session.rollback()


def test_foreign_keys_are_enforced_on_every_engine(session):
    session.add(an_activity(invalidated_by_id=99999))

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


# --- entities and the PROV relations ------------------------------------------------------------------------------


def test_a_metadata_edit_generates_a_value_derived_from_the_one_it_replaced(session):
    sam = a_member()
    first_fetch = an_activity(ActivityKind.METADATA_FETCH, through=Through.BACKGROUND)
    old = Entity(kind=EntityKind.FIELD_VALUE, subject_id="media:3", created_at=NOW,
                 attributes={"field": "title", "value": "Dune Messiah"}, generated_by=first_fetch)
    edit = an_activity(through=Through.WEB, started_at=NOW + timedelta(days=1))
    edit.associations = [Association(agent=sam, role=AssociationRole.RESPONSIBLE)]
    new = Entity(kind=EntityKind.FIELD_VALUE, subject_id="media:3", created_at=NOW + timedelta(days=1),
                 attributes={"field": "title", "value": "Dune: Messiah"}, generated_by=edit)
    media = Entity(kind=EntityKind.MEDIA, subject_id="3", created_at=NOW)
    session.add_all([first_fetch, old, edit, new, media])
    session.flush()
    session.add_all([
        Usage(activity_id=edit.id, entity_id=old.id),
        Derivation(generated_entity_id=new.id, used_entity_id=old.id, activity_id=edit.id),
    ])
    session.commit()
    session.expire_all()

    value = session.scalars(select(Entity).where(Entity.attributes["value"].as_string() == "Dune: Messiah")).one()

    assert [entity.attributes["value"] for entity in value.derived_from] == ["Dune Messiah"]
    assert value.generated_by.kind == "metadata_edit"
    assert [entity.attributes["value"] for entity in value.generated_by.used] == ["Dune Messiah"]
    assert [entity.id for entity in value.generated_by.generated] == [value.id]


def test_an_entity_with_no_generation_is_valid(session):
    session.add(Entity(kind=EntityKind.FIELD_VALUE, subject_id="part:ab12", created_at=NOW,
                       attributes={"field": "title", "value": "As read from the file"}))
    session.commit()

    assert session.scalars(select(Entity)).one().generated_by is None


def test_a_claim_like_entity_is_attributed_to_a_service(session):
    provider = Agent(kind=AgentKind.SERVICE, reference="audnexus", name="Audnexus", created_at=NOW)
    value = Entity(kind=EntityKind.FIELD_VALUE, subject_id="media:3", created_at=NOW,
                   attributes={"field": "narrator", "value": "Scott Brick"})
    value.attributed_to = [provider]
    session.add(value)
    session.commit()
    session.expire_all()

    assert [agent.name for agent in session.scalars(select(Entity)).one().attributed_to] == ["Audnexus"]
    assert session.scalars(select(Attribution)).one().agent_id == provider.id


def test_an_entity_can_be_found_by_the_thing_it_is_about(session):
    session.add_all([
        Entity(kind=EntityKind.COPY, subject_id="42", created_at=NOW),
        Entity(kind=EntityKind.COPY, subject_id="43", created_at=NOW),
        Entity(kind=EntityKind.MEDIA, subject_id="42", created_at=NOW),
    ])
    session.commit()

    found = session.scalars(select(Entity).where(Entity.kind == "copy", Entity.subject_id == "42")).all()

    assert len(found) == 1


def test_an_entity_reverted_by_an_undo_points_at_it(session):
    edit = an_activity()
    undo = an_activity(ActivityKind.UNDO, started_at=NOW + timedelta(hours=1))
    value = Entity(kind=EntityKind.FIELD_VALUE, subject_id="media:3", created_at=NOW, generated_by=edit,
                   invalidated_by=undo)
    session.add_all([edit, undo, value])
    session.commit()
    session.expire_all()

    assert session.scalars(select(Entity)).one().invalidated_by.kind == "undo"


def test_an_entity_is_never_derived_from_itself(session):
    thing = Entity(kind=EntityKind.COPY, subject_id="1", created_at=NOW)
    session.add(thing)
    session.flush()
    session.add(Derivation(generated_entity_id=thing.id, used_entity_id=thing.id))

    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_the_same_association_is_not_recorded_twice(session):
    member = a_member()
    edit = an_activity()
    edit.associations = [Association(agent=member, role=AssociationRole.RESPONSIBLE),
                         Association(agent=member, role=AssociationRole.RESPONSIBLE)]
    session.add(edit)

    with pytest.raises(Exception):
        session.flush()
    session.rollback()


@pytest.mark.parametrize("kind", ["claim", "moment"])  # a claim is a field of a kept record, not an entity (#167)
def test_an_entity_kind_outside_the_set_is_refused(kind):
    with pytest.raises(ValueError, match="closed"):
        Entity(kind=kind, created_at=NOW)


def test_a_role_outside_the_set_is_refused():
    with pytest.raises(ValueError, match="closed"):
        Association(role="spectator")


# --- the journal --------------------------------------------------------------------------------------------------


def test_a_move_keeps_its_journal_with_the_crash_recovery_fields(migrated, session):
    move = an_activity(ActivityKind.MOVE, through=Through.BACKGROUND)
    move.journal = JournalEntry(
        source_path="/downloads/complete/Dune.epub",
        destination_path="/books/Frank Herbert/Dune/Dune - Frank Herbert.epub",
        temp_path="/books/Frank Herbert/Dune/.Dune - Frank Herbert.epub.part",
        method=JournalMethod.COPY,
        expected_size=3_500_000_000,
        content_hash="a" * 64,
        state=JournalState.INTENDED,
    )
    session.add(move)
    session.commit()
    move_id = move.id
    session.close()

    with get_session_factory(migrated)() as reader:
        read = reader.get(Activity, move_id)

        assert read.outcome == "pending"
        assert read.journal.state == "intended"
        assert read.journal.method == "copy"
        assert read.journal.expected_size == 3_500_000_000  # past 32 bits, so the column is a big integer
        assert read.journal.temp_path.endswith(".part")
        assert read.journal.content_hash == "a" * 64

        read.journal.state = JournalState.DONE
        read.outcome = ActivityOutcome.SUCCEEDED
        read.ended_at = NOW + timedelta(minutes=1)
        reader.commit()
        reader.expire_all()
        assert reader.get(JournalEntry, move_id).state == "done"


def test_a_restart_can_find_the_moves_that_were_started_and_not_finished(session):
    for index, state in enumerate([JournalState.INTENDED, JournalState.DONE, JournalState.INTENDED]):
        move = an_activity(ActivityKind.MOVE, through=Through.BACKGROUND)
        move.journal = JournalEntry(source_path=f"/in/{index}", destination_path=f"/out/{index}",
                                    method=JournalMethod.RENAME, expected_size=10, content_hash="b" * 64, state=state)
        session.add(move)
    session.commit()

    unfinished = session.scalars(select(JournalEntry.source_path).where(JournalEntry.state == "intended")
                                 .order_by(JournalEntry.source_path)).all()

    assert unfinished == ["/in/0", "/in/2"]


def test_an_activity_has_at_most_one_journal_entry(session):
    move = an_activity(ActivityKind.MOVE)
    move.journal = JournalEntry(source_path="/a", destination_path="/b", method=JournalMethod.RENAME,
                                expected_size=1, content_hash="c" * 64)
    session.add(move)
    session.flush()
    session.add(JournalEntry(activity_id=move.id, source_path="/a2", destination_path="/b2",
                             method=JournalMethod.RENAME, expected_size=1, content_hash="d" * 64))

    with pytest.raises(Exception):
        session.flush()
    session.rollback()


@pytest.mark.parametrize("field, value", [("method", "teleport"), ("state", "maybe")])
def test_a_journal_method_or_state_outside_the_set_is_refused(field, value):
    with pytest.raises(ValueError, match="closed"):
        JournalEntry(**{field: value})


def test_the_vocabulary_names_match_the_adrs():
    assert {kind.value for kind in AgentKind} == {"member", "library", "service", "api_key"}
    assert {way.value for way in Through} >= {"web", "api", "mcp", "cli"}
    assert {kind.value for kind in EntityKind} == {
        "media", "series", "copy", "recycled_copy", "part", "field_value", "trust_score", "wantlist", "follow", "grab",
        "release", "setting", "member", "api_key"}
