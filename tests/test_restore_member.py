"""Removed members in History (#115) and restoring one (#116)."""
from __future__ import annotations

import html

import pytest
from libraryassembler.database import session_scope
from libraryassembler.library import fields, media as media_service
from libraryassembler.members import Acting, Role, keys, service
from libraryassembler.members.models import Member
from libraryassembler.provenance import Entity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.refusal import Refusal
from sqlalchemy import select

PASSWORD = "correct horse battery staple"
NEW_PASSWORD = "a brand new passphrase 42"


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def house(ready_app, add_member, sign_in):
    """Ana (admin) and Sam (member) with a browser each; Sam has made a media and edited it."""
    app = ready_app
    ids = {"Ana": add_member(app, "Ana", role="admin"), "Sam": add_member(app, "Sam", role="member")}
    browsers = {}
    for name in ids:
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    with app.app_context(), session_scope(app) as session:
        sam = Acting(Actor.member(ids["Sam"], "Sam"), Role.MEMBER, Through.WEB, ids["Sam"])
        media = media_service.create_media(session, sam, kind="book", title="Dune")
        fields.edit(session, sam, media.id, {"title": "Dune (1965)"})
    return app, ids, browsers


def ana_acting(ids):
    return Acting(Actor.member(ids["Ana"], "Ana"), Role.ADMIN, Through.WEB, ids["Ana"])


def remove(app, ids, name="Sam"):
    with app.app_context(), session_scope(app) as session:
        service.remove_member(session, ana_acting(ids), ids[name])


# --- #115: a removed member is named as removed ---------------------------------------------------------------------


def test_history_names_a_removed_member_as_removed_wherever_it_names_them(house):
    app, ids, browsers = house
    before = text(browsers["Ana"].get("/media/1"))
    assert "by Sam," in before and "(removed)" not in before

    remove(app, ids)
    page = text(browsers["Ana"].get("/media/1"))

    assert "Added to the library</strong> by Sam (removed)" in page
    assert "Details edited</strong> by Sam (removed)" in page
    assert "by Sam (removed), " in page  # the field's source too
    admin = text(browsers["Ana"].get("/history"))
    assert "by Sam (removed)" in admin and "by Ana" in admin and "Ana (removed)" not in admin


def test_the_person_and_the_api_carry_the_removal(house):
    app, ids, browsers = house
    remove(app, ids)
    with app.app_context(), session_scope(app) as session:
        item = history.media_history(session, 1).items[0]
        origin = history.field_origin(session, 1, "title")

        assert item.responsible.removed and item.responsible.label == "Sam (removed)" and item.by == "Sam (removed)"
        assert origin.current.source.removed and origin.derived_from[0].source.label == "Sam (removed)"
        assert not history.member_history(session, ids["Ana"]).items[0].responsible.removed


def test_a_removed_members_name_taken_by_a_new_member_does_not_make_the_new_one_removed(house):
    app, ids, browsers = house
    remove(app, ids)
    with app.app_context(), session_scope(app) as session:
        from libraryassembler.members import passwords

        with app.test_request_context():
            hashed = passwords.hash_password(PASSWORD)
        newer = service.create_member(session, ana_acting(ids), name="Sam", role=Role.MEMBER, password_hash=hashed)
        session.flush()
        media_service.create_media(session, Acting(Actor.member(newer.id, "Sam"), Role.MEMBER, Through.WEB, newer.id),
                                   kind="book", title="Emma")
        items = history.activity_log(session, kind=ActivityKind.MEDIA_ADDED).items

    assert [item.by for item in items] == ["Sam", "Sam (removed)"]


# --- #116: bringing one back -----------------------------------------------------------------------------------------


def test_an_admin_sees_the_removed_members_and_can_bring_one_back_with_a_new_password(house, sign_in, csrf_token):
    app, ids, browsers = house
    remove(app, ids)
    members = text(browsers["Ana"].get("/settings/members"))
    assert "Removed members" in members and "Sam" in members.split("Removed members")[1]
    assert f'/settings/members/{ids["Sam"]}/restore' in members

    token = csrf_token(browsers["Ana"], "/settings/members")
    done = browsers["Ana"].post(f"/settings/members/{ids['Sam']}/restore",
                                data={"csrf_token": token, "password": NEW_PASSWORD})

    assert "Sam is back" in text(browsers["Ana"].get(done.headers["Location"]))
    sam = app.test_client()
    assert sign_in(sam, "Sam", NEW_PASSWORD).status_code == 303
    old = sign_in(app.test_client(), "Sam", PASSWORD)
    assert old.headers["Location"].startswith("/sign-in")  # the old password is gone: back to the sign-in page
    assert "Removed members" not in text(browsers["Ana"].get("/settings/members"))
    assert "by Sam (removed)" not in text(browsers["Ana"].get("/media/1"))  # and History reads as before


def test_a_restored_member_keeps_their_history_role_and_has_no_working_keys(house, csrf_token):
    app, ids, browsers = house
    with app.app_context(), session_scope(app) as session:
        key, _ = keys.create_key(session, Acting(Actor.member(ids["Sam"], "Sam"), Role.MEMBER, Through.WEB,
                                                 ids["Sam"]), label="laptop", scope="read_write")
    remove(app, ids)
    with app.app_context(), session_scope(app) as session:
        from libraryassembler.members import passwords

        with app.test_request_context():
            hashed = passwords.hash_password(NEW_PASSWORD)
        member = service.restore_member(session, ana_acting(ids), ids["Sam"], hashed)
        assert (member.name, member.role, member.removed_at) == ("Sam", "member", None) and member.session_counter == 2
        kinds = [item.kind for item in history.member_history(session, ids["Sam"]).items]
        assert kinds == ["member_restored", "member_removed", "member_added"]
        entity_removed = [e.attributes["removed"] for e in session.scalars(
            select(Entity).where(Entity.subject_id == str(ids["Sam"]), Entity.kind == "member").order_by(Entity.id))]
        assert entity_removed == [False, True, False]
        assert history.media_history(session, 1).items[0].by == "Sam"
    assert app.test_client().get("/api/v1/me", headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_a_restore_is_refused_for_a_member_who_is_here_or_whose_name_has_been_taken(house, csrf_token):
    app, ids, browsers = house
    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal) as here:
            service.restore_member(session, ana_acting(ids), ids["Sam"], "hash")
    assert here.value.code == "member_not_removed" and "has not been removed" in here.value.detail

    remove(app, ids)
    with app.app_context(), session_scope(app) as session:
        from libraryassembler.members import passwords

        with app.test_request_context():
            hashed = passwords.hash_password(PASSWORD)
        service.create_member(session, ana_acting(ids), name="sam", role=Role.MEMBER, password_hash=hashed)
        with pytest.raises(Refusal) as taken:
            service.restore_member(session, ana_acting(ids), ids["Sam"], hashed)
        assert taken.value.code == "member_name_taken" and taken.value.status == 409
        removed = session.get(Member, ids["Sam"])
        assert removed.removed_at is not None and removed.password_hash is None


def test_a_member_who_does_not_exist_cannot_be_restored_and_a_weak_password_is_refused(house, csrf_token):
    app, ids, browsers = house
    remove(app, ids)
    with app.app_context(), session_scope(app) as session:
        with pytest.raises(service.NoSuchMember):
            service.restore_member(session, ana_acting(ids), 999, "hash")

    token = csrf_token(browsers["Ana"], "/settings/members")
    weak = browsers["Ana"].post(f"/settings/members/{ids['Sam']}/restore",
                                data={"csrf_token": token, "password": "short"})

    assert "password is too short" in text(browsers["Ana"].get(weak.headers["Location"]))
    with app.app_context(), session_scope(app) as session:
        assert session.get(Member, ids["Sam"]).removed_at is not None


def test_only_an_admin_may_restore_and_nobody_signed_out(house, csrf_token):
    app, ids, browsers = house
    remove(app, ids)
    other = app.test_client()
    with app.app_context(), session_scope(app) as session:
        from libraryassembler.members import passwords

        with app.test_request_context():
            hashed = passwords.hash_password(PASSWORD)
        member = service.create_member(session, ana_acting(ids), name="Eve", role=Role.MEMBER, password_hash=hashed)
        session.flush()
        eve = member.id

    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal) as denied:
            service.restore_member(session, Acting(Actor.member(eve, "Eve"), Role.MEMBER, Through.WEB, eve),
                                   ids["Sam"], "hash")
    assert denied.value.code == "role_admin_only"
    assert other.post(f"/settings/members/{ids['Sam']}/restore").status_code in (303, 400)  # signed out
