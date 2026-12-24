"""Members and roles (#84, spec 3 and 4.1).

The ticket's three: the last-admin refusal, the role check for each admin-only area, and a removed member's name in
History. Around them: what a member is, that every change is recorded through the recording API, and that a refusal
changes nothing.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from flask import g
from libraryassembler import reasons, ui
from libraryassembler.members import Acting, Area, Member, NoSuchMember, Role, roles, service
from libraryassembler.members.roles import ADMIN_AREAS, MEMBER_AREAS
from libraryassembler.provenance import Activity, Agent, Entity, history
from libraryassembler.provenance.vocabulary import ActivityKind, EntityKind
from libraryassembler.refusal import STATUS_FOR_REASON, Refusal
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

HASH = "not-a-real-hash"
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


@pytest.fixture
def session(db_session):
    return db_session


@pytest.fixture
def ana(session):
    """The first admin, made the way the command line makes one."""
    return service.create_member(session, Acting.command_line(), name="Ana", role=Role.ADMIN, password_hash=HASH,
                                 now=at(0))


@pytest.fixture
def sam(session, ana):
    return service.create_member(session, Acting.of(ana), name="Sam", role=Role.MEMBER, password_hash=HASH,
                                 now=at(1))


# --- what a member is ---------------------------------------------------------------------------------------------


def test_a_member_has_a_name_a_role_a_password_hash_a_session_counter_and_a_creation_time(session, ana):
    session.commit()
    stored = session.scalars(select(Member)).one()

    assert (stored.name, stored.role, stored.password_hash, stored.session_counter) == ("Ana", "admin", HASH, 0)
    assert stored.created_at == at(0)
    assert stored.removed_at is None and stored.is_admin and stored.active


def test_a_role_is_admin_or_member_and_nothing_else(session):
    with pytest.raises(ValueError, match="not a role"):
        Member(name="X", name_key="x", role="owner", password_hash=HASH, session_counter=0, created_at=at(0))
    assert [role.value for role in Role] == ["admin", "member"]


def test_names_are_the_same_in_any_case_and_the_second_is_refused(session, ana):
    with pytest.raises(Refusal) as refused:
        service.create_member(session, Acting.of(ana), name="  ANA ", role=Role.MEMBER, password_hash=HASH)

    assert refused.value.code == "member_name_taken"
    assert refused.value.detail == "There is already a member called “ANA”."
    assert service.find(session, "ana").id == ana.id


@pytest.mark.parametrize("name, problem", [
    ("", "cannot be empty"),
    ("   ", "cannot be empty"),
    ("x" * 101, "cannot be longer than 100 characters"),
    ("Sam\nJones", "cannot hold control or invisible characters"),
    ("Sam​Jones", "cannot hold control or invisible characters"),
])
def test_a_name_that_cannot_be_shown_is_refused_with_the_problem_named(session, ana, name, problem):
    with pytest.raises(Refusal) as refused:
        service.create_member(session, Acting.of(ana), name=name, role=Role.MEMBER, password_hash=HASH)

    assert refused.value.code == "member_name_invalid"
    assert problem in refused.value.detail


def test_a_name_is_kept_in_one_unicode_form(session, ana):
    member = service.create_member(session, Acting.of(ana), name="René", role=Role.MEMBER, password_hash=HASH)

    assert member.name == "René"
    assert service.find(session, "RENÉ").id == member.id
    assert service.find(session, "René").id == member.id


def test_the_database_itself_refuses_two_active_members_of_one_name(session, ana):
    session.add(Member(name="Ana", name_key=ana.name_key, role="member", password_hash=HASH, session_counter=0,
                       created_at=at(2)))
    with pytest.raises(IntegrityError):
        session.flush()


def test_an_active_member_without_a_password_is_refused_by_the_database(session):
    session.add(Member(name="Nobody", name_key="nobody", role="member", password_hash=None, session_counter=0,
                       created_at=at(2)))
    with pytest.raises(IntegrityError):
        session.flush()


def test_the_name_of_a_removed_member_can_be_taken_again_by_a_new_member(session, ana, sam):
    service.remove_member(session, Acting.of(ana), sam.id, now=at(2))
    newer = service.create_member(session, Acting.of(ana), name="Sam", role=Role.MEMBER, password_hash=HASH,
                                  now=at(3))

    assert newer.id != sam.id
    assert service.find(session, "Sam").id == newer.id
    assert [member.id for member in service.members(session, include_removed=True) if member.name == "Sam"] == [
        sam.id, newer.id]


def test_members_are_listed_by_name_and_the_removed_only_when_asked_for(session, ana, sam):
    service.create_member(session, Acting.of(ana), name="Bo", role=Role.MEMBER, password_hash=HASH)
    service.remove_member(session, Acting.of(ana), sam.id)

    assert [member.name for member in service.members(session)] == ["Ana", "Bo"]
    assert [member.name for member in service.members(session, include_removed=True)] == ["Ana", "Bo", "Sam"]


# --- roles: the one check -----------------------------------------------------------------------------------------


def test_the_admin_only_areas_are_the_ones_the_spec_names():
    assert {area.value for area in ADMIN_AREAS} == {
        "household settings", "connections", "members", "adoption", "relocation"}
    assert {area.value for area in MEMBER_AREAS} == {"requests", "follows", "review", "organization", "undo"}
    assert ADMIN_AREAS | MEMBER_AREAS == set(Area) and not ADMIN_AREAS & MEMBER_AREAS


@pytest.mark.parametrize("area", sorted(ADMIN_AREAS, key=str))
def test_an_admin_only_area_is_refused_to_a_member_and_open_to_an_admin(area):
    assert roles.may(Role.ADMIN, area)
    assert not roles.may(Role.MEMBER, area)
    roles.require(Role.ADMIN, area)
    with pytest.raises(Refusal) as refused:
        roles.require(Role.MEMBER, area)
    assert refused.value.code == "role_admin_only"
    assert refused.value.details == {"area": area.value}
    assert refused.value.detail == f"Only an admin may change {area.value}."
    assert refused.value.status == 403


@pytest.mark.parametrize("area", sorted(MEMBER_AREAS, key=str))
@pytest.mark.parametrize("role", list(Role))
def test_what_a_member_may_do_an_admin_may_do_too(role, area):
    assert roles.may(role, area)
    roles.require(role, area)


def test_the_check_takes_a_role_by_its_name_too():
    assert roles.may("admin", Area.MEMBERS) and not roles.may("member", Area.MEMBERS)
    with pytest.raises(ValueError):
        roles.may("owner", Area.MEMBERS)


@pytest.mark.parametrize("area", sorted(ADMIN_AREAS, key=str))
def test_a_member_cannot_undo_what_only_an_admin_could_have_done(area):
    assert not roles.may_undo(Role.MEMBER, area)
    assert roles.may_undo(Role.ADMIN, area)
    with pytest.raises(Refusal) as refused:
        roles.require_undo(Role.MEMBER, area, "Changing the ebook root")
    assert refused.value.code == "undo_admin_only"
    assert refused.value.detail == "Changing the ebook root can be undone only by an admin."


@pytest.mark.parametrize("area", sorted(MEMBER_AREAS, key=str))
def test_a_member_can_undo_what_a_member_could_have_done(area):
    assert roles.may_undo(Role.MEMBER, area)
    roles.require_undo(Role.MEMBER, area, "Organizing a copy")


def test_every_service_that_changes_members_asks_the_role_check(session, ana, sam):
    as_member = Acting.of(sam)

    for call in (
        lambda: service.create_member(session, as_member, name="Bo", role=Role.MEMBER, password_hash=HASH),
        lambda: service.change_role(session, as_member, ana.id, Role.MEMBER),
        lambda: service.remove_member(session, as_member, ana.id),
    ):
        with pytest.raises(Refusal) as refused:
            call()
        assert refused.value.code == "role_admin_only"
        assert refused.value.details == {"area": "members"}
    assert [member.name for member in service.members(session)] == ["Ana", "Sam"]
    assert ana.role == "admin" and ana.removed_at is None


def test_the_menu_asks_the_same_check_for_the_signed_in_member(app, session, ana, sam):
    with app.test_request_context("/"):
        assert ui.is_admin() is False  # nobody signed in
        g.member = sam
        assert ui.is_admin() is False
        assert [item.label for item in ui.visible_menu()][-1] == "Follows"
        g.member = ana
        assert ui.is_admin() is True
        assert [item.label for item in ui.visible_menu()][-1] == "Settings"


# --- at least one admin -------------------------------------------------------------------------------------------


def test_the_last_admin_cannot_be_demoted(session, ana, sam):
    with pytest.raises(Refusal) as refused:
        service.change_role(session, Acting.of(ana), ana.id, Role.MEMBER)

    assert refused.value.code == "member_last_admin"
    assert refused.value.detail == "Ana is the last admin and cannot be demoted. Make another member an admin first."
    assert refused.value.status == 409
    assert ana.role == "admin"


def test_the_last_admin_cannot_be_removed(session, ana, sam):
    with pytest.raises(Refusal) as refused:
        service.remove_member(session, Acting.of(ana), ana.id)

    assert refused.value.code == "member_last_admin"
    assert "cannot be removed" in refused.value.detail
    assert ana.removed_at is None and ana.password_hash == HASH and ana.session_counter == 0


def test_a_refused_change_is_not_recorded(session, ana, sam):
    session.flush()
    before = session.scalars(select(Activity.id)).all()

    with pytest.raises(Refusal):
        service.remove_member(session, Acting.of(ana), ana.id)

    assert session.scalars(select(Activity.id)).all() == before


def test_an_admin_can_go_once_there_is_another(session, ana, sam):
    service.change_role(session, Acting.of(ana), sam.id, Role.ADMIN, now=at(2))

    service.change_role(session, Acting.of(sam), ana.id, Role.MEMBER, now=at(3))

    assert (ana.role, sam.role) == ("member", "admin")
    with pytest.raises(Refusal, match="last admin"):
        service.remove_member(session, Acting.of(sam), sam.id)
    service.change_role(session, Acting.of(sam), ana.id, Role.ADMIN)
    service.remove_member(session, Acting.of(ana), sam.id)
    assert [member.name for member in service.members(session) if member.is_admin] == ["Ana"]


def test_a_removed_admin_no_longer_counts(session, ana, sam):
    bo = service.create_member(session, Acting.of(ana), name="Bo", role=Role.ADMIN, password_hash=HASH)
    service.remove_member(session, Acting.of(ana), bo.id)
    service.remove_member(session, Acting.of(ana), sam.id)

    with pytest.raises(Refusal, match="last admin"):
        service.change_role(session, Acting.of(ana), ana.id, Role.MEMBER)


def test_the_library_has_an_admin_once_one_exists_and_not_after_the_last_is_gone(session):
    assert service.has_admin(session) is False

    admin = service.create_member(session, Acting.command_line(), name="Ana", role=Role.ADMIN, password_hash=HASH)
    assert service.has_admin(session) is True

    admin.removed_at = at(5)  # a restore gone wrong, or a hand edit: the answer is still computed, not remembered
    session.flush()
    assert service.has_admin(session) is False


def test_the_admins_are_locked_while_one_is_demoted_so_two_at_once_cannot_both_pass(session, ana, sam):
    statements = []
    from sqlalchemy import event

    event.listen(session.get_bind(), "before_cursor_execute", lambda *args: statements.append(args[2]))
    service.create_member(session, Acting.of(ana), name="Bo", role=Role.ADMIN, password_hash=HASH)
    service.change_role(session, Acting.of(ana), ana.id, Role.MEMBER)

    admins_query = select(Member).where(Member.role == "admin", Member.removed_at.is_(None)).with_for_update()
    assert "FOR UPDATE" in str(admins_query.compile(dialect=postgresql.dialect()))
    assert any("member" in text and "role" in text for text in statements)


def test_changing_to_the_role_a_member_already_has_does_nothing(session, ana, sam):
    session.flush()
    before = session.scalars(select(Activity.id)).all()

    assert service.change_role(session, Acting.of(ana), sam.id, Role.MEMBER) is sam
    assert session.scalars(select(Activity.id)).all() == before


def test_there_is_no_such_member_to_change_or_remove(session, ana):
    with pytest.raises(NoSuchMember):
        service.change_role(session, Acting.of(ana), 999, Role.ADMIN)
    with pytest.raises(NoSuchMember):
        service.remove_member(session, Acting.of(ana), 999)


def test_a_removed_member_is_no_longer_there_to_change_or_remove_again(session, ana, sam):
    service.remove_member(session, Acting.of(ana), sam.id)

    with pytest.raises(NoSuchMember):
        service.remove_member(session, Acting.of(ana), sam.id)
    with pytest.raises(NoSuchMember):
        service.change_role(session, Acting.of(ana), sam.id, Role.ADMIN)


def test_removing_a_member_ends_their_sessions_and_their_password(session, ana, sam):
    service.remove_member(session, Acting.of(ana), sam.id, now=at(2))

    assert (sam.password_hash, sam.session_counter, sam.removed_at) == (None, 1, at(2))
    assert not sam.active and not sam.is_admin
    assert service.find(session, "Sam") is None


# --- recorded through the recording API ---------------------------------------------------------------------------


def _activities(session):
    return session.scalars(select(Activity).order_by(Activity.id)).all()


def test_every_member_change_is_an_activity_with_who_when_and_how(session, ana, sam):
    service.change_role(session, Acting.of(ana), sam.id, Role.ADMIN, now=at(2))
    service.remove_member(session, Acting.of(ana), sam.id, now=at(3))

    log = history.activity_log(session).items

    assert [(item.kind, item.by, item.through, item.outcome) for item in reversed(log)] == [
        ("member_added", "cli", "cli", "succeeded"),
        ("member_added", "Ana", "web", "succeeded"),
        ("member_role_changed", "Ana", "web", "succeeded"),
        ("member_removed", "Ana", "web", "succeeded"),
    ]
    assert [item.kind for item in log][0] == ActivityKind.MEMBER_REMOVED.value


def test_the_command_line_is_the_library_acting_by_component_and_not_a_member(session, ana):
    first = history.activity_log(session).items[0]

    assert first.responsible.kind == "library" and first.responsible.name == "cli"
    assert first.through == "cli"


def test_each_version_of_a_member_is_derived_from_the_one_before(session, ana, sam):
    service.change_role(session, Acting.of(ana), sam.id, Role.ADMIN, now=at(2))
    service.remove_member(session, Acting.of(ana), sam.id, now=at(3))
    session.flush()

    versions = session.scalars(select(Entity).where(Entity.kind == EntityKind.MEMBER.value,
                                                    Entity.subject_id == str(sam.id)).order_by(Entity.id)).all()

    assert [version.attributes for version in versions] == [
        {"name": "Sam", "role": "member", "removed": False},
        {"name": "Sam", "role": "admin", "removed": False},
        {"name": "Sam", "role": "admin", "removed": True},
    ]
    assert [[source.id for source in version.derived_from] for version in versions[1:]] == [
        [versions[0].id], [versions[1].id]]


def test_no_password_hash_reaches_the_spine(session, ana, sam):
    service.change_role(session, Acting.of(ana), sam.id, Role.ADMIN)
    session.flush()

    recorded = [entity.attributes for entity in session.scalars(select(Entity)).all()]

    assert recorded and not any(HASH in str(attributes) for attributes in recorded)
    assert not any("password" in str(attributes) for attributes in recorded)


# --- a removed member stays in History as a name ------------------------------------------------------------------


def test_a_removed_members_name_stays_in_history_on_what_they_did_and_on_what_was_done_to_them(session, ana, sam):
    bo = service.create_member(session, Acting.of(ana), name="Bo", role=Role.ADMIN, password_hash=HASH, now=at(2))
    service.create_member(session, Acting.of(bo), name="Cy", role=Role.MEMBER, password_hash=HASH, now=at(3))
    service.remove_member(session, Acting.of(ana), bo.id, now=at(4))

    by_bo = history.activity_log(session, member=bo.id).items
    to_bo = history.member_history(session, bo.id).items

    assert [(item.kind, item.by) for item in by_bo] == [("member_added", "Bo (removed)")]  # #115
    assert [(item.kind, item.by) for item in to_bo] == [("member_removed", "Ana"), ("member_added", "Ana")]
    assert session.scalars(select(Agent.name).where(Agent.reference == str(bo.id))).one() == "Bo"
    assert service.find(session, "Bo") is None


def test_a_name_in_history_survives_the_name_being_taken_by_someone_new(session, ana, sam):
    service.change_role(session, Acting.of(ana), sam.id, Role.ADMIN, now=at(2))
    service.create_member(session, Acting.of(sam), name="Cy", role=Role.MEMBER, password_hash=HASH, now=at(3))
    service.remove_member(session, Acting.of(ana), sam.id, now=at(4))
    newer = service.create_member(session, Acting.of(ana), name="Sam", role=Role.MEMBER, password_hash=HASH,
                                  now=at(5))

    assert [item.by for item in history.member_history(session, sam.id).items] == ["Ana", "Ana", "Ana"]
    assert [item.by for item in history.member_history(session, newer.id).items] == ["Ana"]
    assert len({sam.id, newer.id}) == 2
    assert session.scalars(select(Agent.reference).where(Agent.name == "Sam")).one() == str(sam.id)
    assert [item.by for item in history.activity_log(session, member=sam.id).items] == ["Sam (removed)"]


# --- the refusals --------------------------------------------------------------------------------------------------


def test_each_new_refusal_has_a_status_and_a_sentence():
    for code in reasons.codes_for(reasons.Outcome.ACCOUNT):
        assert code in STATUS_FOR_REASON, f"{code} needs an HTTP status"
        assert reasons.get(code).sentence


def test_a_page_that_does_not_catch_a_refusal_shows_it_as_a_page_with_its_status(make_app, open_routes):
    app = make_app("refusal")

    @app.get("/boom")
    def boom():
        roles.require(Role.MEMBER, Area.CONNECTIONS)

    open_routes(app)
    response = app.test_client().get("/boom")

    assert response.status_code == 403
    assert "Only an admin may change connections." in response.get_data(as_text=True)
    assert response.mimetype == "text/html"


def test_the_api_says_the_same_refusal_as_problem_details(make_app, open_routes):
    app = make_app("refusal-api")

    @app.get("/api/v1/boom")
    def boom():
        roles.require(Role.MEMBER, Area.CONNECTIONS)

    open_routes(app)
    response = app.test_client().get("/api/v1/boom")

    assert response.status_code == 403
    assert response.mimetype == "application/problem+json"
    assert response.get_json()["reason"] == "role_admin_only"
    assert response.get_json()["details"] == {"area": "connections"}
