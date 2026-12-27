"""The account page every member has (#90, spec section 5).

The ticket's tests: changing the password and "sign out everywhere" each void other sessions; the page works with no
JavaScript. Around them: a plain member sees it, nothing admin-only is on it, a wrong current password is refused, and
both are recorded in History.
"""
from __future__ import annotations

import pytest
from libraryassembler.database import session_scope
from libraryassembler.members import Member, passwords
from libraryassembler.provenance import Entity, history
from sqlalchemy import select

OLD = "correct horse battery staple"
NEW = "a brand new longer passphrase"
COMMON = min(entry for entry in passwords._common() if len(entry) >= passwords.MIN_LENGTH)


@pytest.fixture
def two_browsers(ready_app, add_member, sign_in):
    """Sam, a plain member, signed in on a laptop and a phone."""
    add_member(ready_app, "Ana", role="admin")
    add_member(ready_app, "Sam", role="member")
    laptop, phone = ready_app.test_client(), ready_app.test_client()
    for client in (laptop, phone):
        assert sign_in(client, "Sam").status_code == 303
    return ready_app, laptop, phone


def signed_in(client) -> bool:
    return client.get("/").status_code == 200


def post(client, csrf_token, path: str, **data):
    return client.post(path, data={"csrf_token": csrf_token(client, "/account"), **data})


def kinds(app, member_name: str = "Sam") -> list[tuple[str, str]]:
    with app.app_context(), session_scope(app) as session:
        sam = session.scalars(select(Member).where(Member.name == member_name)).one()
        return [(item.kind, item.by) for item in history.member_history(session, sam.id).items]


# --- the page ---------------------------------------------------------------------------------------------------


def test_the_page_needs_a_sign_in(ready_app, add_member):
    add_member(ready_app, "Ana", role="admin")

    response = ready_app.test_client().get("/account")

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")


def test_a_plain_member_sees_it_with_their_name_and_role(two_browsers):
    app, laptop, phone = two_browsers

    response = laptop.get("/account")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "<strong>Sam</strong>, a member." in html


def test_an_admin_sees_the_same_page(ready_app, add_member, sign_in):
    add_member(ready_app, "Ana", role="admin")
    client = ready_app.test_client()
    sign_in(client, "Ana")

    assert "<strong>Ana</strong>, an admin." in client.get("/account").get_data(as_text=True)


def test_nothing_admin_only_is_on_a_plain_members_pages(two_browsers):
    app, laptop, phone = two_browsers

    html = laptop.get("/account").get_data(as_text=True)

    assert "/settings" not in html and "Settings" not in html
    assert "disabled" not in html and "aria-disabled" not in html  # hidden, not greyed out


def test_the_name_in_the_header_leads_to_the_page(two_browsers):
    app, laptop, phone = two_browsers

    assert 'class="who" href="/account">Sam<' in laptop.get("/").get_data(as_text=True)


def test_the_page_works_with_no_javascript(two_browsers):
    app, laptop, phone = two_browsers

    html = laptop.get("/account").get_data(as_text=True)

    assert html.count("<script") == 2 and "/static/vendor/htmx/htmx.min.js" in html  # layout script + htmx
    assert not [word for word in html.split() if word.startswith("on") and word.endswith("=")]
    # the header's sign-out, the password, everywhere, and making a key
    assert html.count("<form") == html.count('method="post"') == 4
    assert html.count("<form") == html.count('name="csrf_token"')
    for field in ("current_password", "new_password"):
        assert f'<label for="{field}">' in html and f'id="{field}"' in html


def test_the_page_has_a_place_for_api_keys(two_browsers):
    app, laptop, phone = two_browsers

    html = laptop.get("/account").get_data(as_text=True)

    assert 'id="api-keys"' in html and "You have no keys." in html


# --- changing the password -------------------------------------------------------------------------------------


def test_changing_the_password_signs_out_the_other_browsers_and_not_this_one(two_browsers, csrf_token):
    app, laptop, phone = two_browsers

    response = post(laptop, csrf_token, "/account/password", current_password=OLD, new_password=NEW)

    assert response.status_code == 303 and response.headers["Location"] == "/account#flash"
    assert signed_in(laptop)
    assert not signed_in(phone)


def test_the_message_is_shown_on_the_page_it_lands_on(two_browsers, csrf_token):
    app, laptop, phone = two_browsers
    post(laptop, csrf_token, "/account/password", current_password=OLD, new_password=NEW)

    html = laptop.get("/account").get_data(as_text=True)

    assert "Your password is changed. Every other browser you were signed in on is signed out." in html


def test_the_new_password_signs_in_and_the_old_one_does_not(two_browsers, csrf_token, sign_in):
    app, laptop, phone = two_browsers
    post(laptop, csrf_token, "/account/password", current_password=OLD, new_password=NEW)

    old_way, new_way = app.test_client(), app.test_client()
    sign_in(old_way, "Sam", OLD)
    sign_in(new_way, "Sam", NEW)

    assert not signed_in(old_way) and signed_in(new_way)


def test_the_wrong_current_password_is_refused_and_changes_nothing(two_browsers, csrf_token, sign_in):
    app, laptop, phone = two_browsers

    post(laptop, csrf_token, "/account/password", current_password="not my password", new_password=NEW)

    assert "The current password is not right." in laptop.get("/account").get_data(as_text=True)
    assert signed_in(phone)
    again = app.test_client()
    assert sign_in(again, "Sam", OLD).headers["Location"] == "/"


@pytest.mark.parametrize("new, sentence", [("short", "needs at least 12 characters"),
                                           (COMMON, "list of common passwords")])
def test_a_new_password_that_will_not_do_is_refused_with_the_reason(two_browsers, csrf_token, new, sentence):
    app, laptop, phone = two_browsers

    post(laptop, csrf_token, "/account/password", current_password=OLD, new_password=new)

    page = laptop.get("/account").get_data(as_text=True)
    assert sentence in page and 'role="alert"' in page
    assert signed_in(phone)


def test_the_form_acts_on_the_signed_in_member_and_names_nobody_else(two_browsers, csrf_token):
    app, laptop, phone = two_browsers

    post(laptop, csrf_token, "/account/password", current_password=OLD, new_password=NEW, member_id="1", name="Ana")

    with app.app_context(), session_scope(app) as session:
        names = {member.name: member.session_counter for member in session.scalars(select(Member))}
    assert names == {"Ana": 0, "Sam": 1}


# --- sign out everywhere ---------------------------------------------------------------------------------------


def test_sign_out_everywhere_voids_every_session_this_one_included(two_browsers, csrf_token):
    app, laptop, phone = two_browsers

    response = post(laptop, csrf_token, "/account/sign-out-everywhere")

    assert response.status_code == 303 and response.headers["Location"].startswith("/sign-in")
    assert not signed_in(phone) and not signed_in(laptop)
    assert "You are signed out everywhere." in laptop.get("/sign-in").get_data(as_text=True)


def test_after_signing_out_everywhere_the_same_password_signs_in_again(two_browsers, csrf_token, sign_in):
    app, laptop, phone = two_browsers
    post(laptop, csrf_token, "/account/sign-out-everywhere")

    assert sign_in(laptop, "Sam").headers["Location"] == "/" and signed_in(laptop)


def test_sign_out_everywhere_leaves_other_members_signed_in(two_browsers, csrf_token, sign_in):
    app, laptop, phone = two_browsers
    ana = app.test_client()
    sign_in(ana, "Ana")

    post(laptop, csrf_token, "/account/sign-out-everywhere")

    assert signed_in(ana)


def test_both_forms_need_the_form_token(two_browsers):
    app, laptop, phone = two_browsers

    assert laptop.post("/account/password", data={"current_password": OLD, "new_password": NEW}).status_code == 400
    assert laptop.post("/account/sign-out-everywhere").status_code == 400
    assert signed_in(laptop) and signed_in(phone)


# --- History ---------------------------------------------------------------------------------------------------


def test_both_are_recorded_in_the_members_history_without_any_password(two_browsers, csrf_token):
    app, laptop, phone = two_browsers
    post(laptop, csrf_token, "/account/password", current_password=OLD, new_password=NEW)
    post(laptop, csrf_token, "/account/sign-out-everywhere")

    assert kinds(app) == [("signed_out_everywhere", "Sam"), ("password_changed", "Sam"), ("member_added", "cli")]
    with app.app_context(), session_scope(app) as session:
        recorded = " ".join(str(entity.attributes) for entity in session.scalars(select(Entity)))
        recorded += " ".join(str(item) for item in history.activity_log(session).items)
    assert OLD not in recorded and NEW not in recorded and "argon2" not in recorded
