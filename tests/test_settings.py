"""The household settings store and the write-only secret pattern (#119, ADR 0006, spec 4.2 and section 6).

The ticket's tests: defaults read back; a change by an admin is recorded with old and new; a member's change is refused
with a reason; a secret is never returned or recorded. Around them: every type is checked, a form with one bad field
changes nothing, and the pages work with no script.
"""
from __future__ import annotations

import html
import json
import secrets

import pytest
from libraryassembler import reasons
from libraryassembler.database import session_scope
from libraryassembler.members import Acting, service as members
from libraryassembler.provenance import Entity, history
from libraryassembler.provenance.vocabulary import ActivityKind
from libraryassembler.refusal import Refusal
from libraryassembler.settings import GROUPS, REGISTRY, Setting, SettingRow, Type, registry, service
from sqlalchemy import select

# Made fresh for each run, so no secret-looking literal sits in the file (and none is ever a real one).
TOKEN = "hc-live-" + secrets.token_hex(10)


@pytest.fixture
def house(ready_app, add_member, sign_in):
    """Ana (admin) and Sam (member), each signed in on a browser."""
    ids = {"Ana": add_member(ready_app, "Ana", role="admin"), "Sam": add_member(ready_app, "Sam", role="member")}
    browsers = {}
    for name in ids:
        browsers[name] = ready_app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return ready_app, ids, browsers


@pytest.fixture
def temporary_settings():
    """Register settings of every type for one test and take them out again."""
    added: list[str] = []

    def _add(*settings: Setting) -> None:
        registry.register(*settings)
        added.extend(setting.key for setting in settings)

    yield _add
    for key in added:
        REGISTRY.pop(key, None)


def acting(app, name: str) -> Acting:
    with app.app_context(), session_scope(app) as session:
        return Acting.of(members.find(session, name))


def post(client, csrf_token, group: str, **data):
    if group == "metadata":
        data.setdefault("open_library_enabled", "on")  # a browser sends a checked box; an unchecked one is left out
        data.setdefault("audnexus_enabled", "on")
    return client.post(f"/settings/{group}", data={"csrf_token": csrf_token(client, f"/settings/{group}"), **data})


def flash_text(client, path: str) -> str:
    return html.unescape(client.get(path).get_data(as_text=True))


# --- the list ---------------------------------------------------------------------------------------------------


def test_the_defaults_are_the_ones_of_section_6_of_the_spec(db_session):
    expected = {
        "stall_timeout_hours": 24, "retry_cap": 5, "max_concurrent_grabs": 3, "seed_ratio": 1.0, "seed_days": 7,
        "follow_sync_days": 7, "follow_batch_threshold": 10, "retention_mode": "days", "retention_days": 14,
        "upload_max_file_gb": 2.0, "upload_max_files": 100, "drop_folder": None, "household_language": "English",
        "placement_usenet": "default", "placement_torrent": "default", "placement_upload": "default",
        "placement_adoption": "default", "hardcover_token": None,
    }

    assert {key: service.get(db_session, key) for key in expected} == expected
    assert set(expected) <= set(REGISTRY)


def test_every_default_passes_its_own_checks_and_every_setting_has_a_group_and_a_label():
    for setting in REGISTRY.values():
        assert setting.group in GROUPS and setting.label.strip(), setting.key
        if setting.default is not None:
            assert service.validate(setting, setting.default) == setting.default, setting.key
        else:
            assert setting.nullable, setting.key


def test_a_secret_is_nullable_and_has_no_default():
    token = registry.get("hardcover_token")

    assert token.secret and token.nullable and token.default is None and token.type is Type.SECRET


def test_a_setting_is_registered_once_and_in_a_group_that_exists():
    with pytest.raises(ValueError, match="already registered"):
        registry.register(registry.get("retry_cap"))
    with pytest.raises(ValueError, match="not one of"):
        registry.register(Setting("a_new_key", Type.INT, 1, "nowhere", "A new key"))
    with pytest.raises(KeyError, match="not a household setting"):
        registry.get("no_such_setting")


def test_a_setting_that_was_never_saved_has_no_row_and_reads_as_its_default(db_session):
    assert service.get(db_session, "retry_cap") == 5
    assert db_session.scalars(select(SettingRow)).all() == []


# --- changing: admins only, recorded ---------------------------------------------------------------------------------


def test_a_change_by_an_admin_is_recorded_with_who_when_old_and_new(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        changed = service.change(session, Acting.of(members.find(session, "Ana")), {"retry_cap": 8})
        [item] = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items
        [entity] = session.scalars(select(Entity).where(Entity.kind == "setting")).all()
        assert service.get(session, "retry_cap") == 8

    assert changed == ["retry_cap"]
    assert (item.by, item.through, item.outcome) == ("Ana", "web", "succeeded")
    assert entity.subject_id == "retry_cap" and entity.attributes == {"setting": "retry_cap", "old": 5, "new": 8}


def test_a_change_survives_into_a_new_session(house):
    app, ids, browsers = house
    with app.app_context(), session_scope(app) as session:
        service.change(session, Acting.of(members.find(session, "Ana")), {"household_language": "Português"})

    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "household_language") == "Português"


def test_a_value_equal_to_what_is_there_is_not_a_change_and_is_not_recorded(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        ana = Acting.of(members.find(session, "Ana"))
        assert service.change(session, ana, {"retry_cap": 5}) == []
        service.change(session, ana, {"retry_cap": 6})
        assert service.change(session, ana, {"retry_cap": 6}) == []
        assert len(history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items) == 1


def test_a_plain_member_cannot_change_a_setting_and_is_refused_with_the_reason(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal) as refused:
            service.change(session, Acting.of(members.find(session, "Sam")), {"retry_cap": 9})
        assert service.get(session, "retry_cap") == 5
        assert history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items == []

    assert refused.value.code == "role_admin_only" and refused.value.details == {"area": "household settings"}


def test_the_command_line_may_change_a_setting_as_an_admin_would(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        service.change(session, Acting.command_line(), {"retry_cap": 7})
        [item] = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items

    assert (item.by, item.through) == ("cli", "cli")


# --- every type is checked ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("key, value, problem", [
    ("retry_cap", 0, "must be at least 1"),
    ("retry_cap", 101, "must be at most 100"),
    ("retry_cap", 2.5, "must be a whole number"),
    ("retry_cap", "5", "must be a whole number"),
    ("retry_cap", True, "must be a whole number"),
    ("retry_cap", None, "needs a value"),
    ("seed_ratio", float("nan"), "must be a number"),
    ("seed_ratio", -1, "must be at least 0"),
    ("retention_mode", "forever", "must be one of days, keep, delete_now"),
    ("placement_torrent", "teleport", "must be one of default, move, hardlink, copy"),
    ("household_language", "", "cannot be empty"),
    ("household_language", "x" * 501, "cannot be longer than 500 characters"),
    ("household_language", 5, "must be text"),
])
def test_a_value_that_will_not_do_is_refused_naming_the_setting_and_the_problem(house, key, value, problem):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        before = service.get(session, key)
        with pytest.raises(Refusal) as refused:
            service.change(session, Acting.of(members.find(session, "Ana")), {key: value})
        assert service.get(session, key) == before

    assert refused.value.code == "setting_invalid"
    assert refused.value.detail == f"The setting “{registry.get(key).label}” {problem}."


def test_a_bad_value_among_good_ones_changes_none_of_them(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal):
            service.change(session, Acting.of(members.find(session, "Ana")),
                           {"retry_cap": 9, "max_concurrent_grabs": 0, "household_language": "French"})
        assert [service.get(session, key) for key in ("retry_cap", "max_concurrent_grabs", "household_language")] == [
            5, 3, "English"]
        assert history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items == []


def test_a_whole_number_may_be_given_as_a_float_that_is_one_and_a_float_as_a_whole_number(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        service.change(session, Acting.of(members.find(session, "Ana")), {"retry_cap": 7.0, "seed_ratio": 2})
        assert service.get(session, "retry_cap") == 7 and isinstance(service.get(session, "retry_cap"), int)
        assert service.get(session, "seed_ratio") == 2.0 and isinstance(service.get(session, "seed_ratio"), float)


def test_booleans_and_lists_are_typed_too(house, temporary_settings):
    temporary_settings(Setting("t_switch", Type.BOOL, True, "system", "A switch"),
                       Setting("t_formats", Type.LIST, ["a", "b"], "system", "Formats"))
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        ana = Acting.of(members.find(session, "Ana"))
        with pytest.raises(Refusal, match="must be on or off"):
            service.change(session, ana, {"t_switch": "yes"})
        with pytest.raises(Refusal, match="must be a list"):
            service.change(session, ana, {"t_formats": "a,b"})
        with pytest.raises(Refusal, match="needs at least one entry"):
            service.change(session, ana, {"t_formats": ["  ", ""]})
        service.change(session, ana, {"t_switch": False, "t_formats": [" epub ", "", "mobi"]})
        assert service.get(session, "t_switch") is False and service.get(session, "t_formats") == ["epub", "mobi"]


def test_a_value_that_is_off_is_stored_as_off_and_not_forgotten(house):
    app, ids, browsers = house
    folder = app.config["DATA_DIR"] or None

    with app.app_context(), session_scope(app) as session:
        ana = Acting.of(members.find(session, "Ana"))
        service.change(session, ana, {"drop_folder": "/"})
        service.change(session, ana, {"drop_folder": None})
        assert service.get(session, "drop_folder") is None
        assert json.loads(session.get(SettingRow, "drop_folder").value) is None
    assert folder is None or folder is not None


# --- the drop folder's own check --------------------------------------------------------------------------------


def test_a_drop_folder_must_exist_be_a_full_path_and_be_readable(house, tmp_path):
    app, ids, browsers = house
    folder = tmp_path / "drop"

    with app.app_context(), session_scope(app) as session:
        ana = Acting.of(members.find(session, "Ana"))
        with pytest.raises(Refusal, match="must be a full path"):
            service.change(session, ana, {"drop_folder": "drop"})
        with pytest.raises(Refusal, match="is not a folder that exists"):
            service.change(session, ana, {"drop_folder": str(folder)})
        folder.mkdir()
        service.change(session, ana, {"drop_folder": str(folder)})
        assert service.get(session, "drop_folder") == str(folder)
        folder.chmod(0o000)
        try:
            with pytest.raises(Refusal, match="cannot be read"):
                service.change(session, ana, {"drop_folder": str(folder) + "/"})
        finally:
            folder.chmod(0o700)


# --- the write-only secret pattern ------------------------------------------------------------------------------


def test_a_secret_is_stored_and_never_returned_by_a_view(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        service.change(session, Acting.of(members.find(session, "Ana")), {"hardcover_token": TOKEN})
        shown = service.view(session, "hardcover_token")
        stored = session.get(SettingRow, "hardcover_token")
        assert json.loads(stored.value) == TOKEN, "stored in plain text, behind file permissions (ADR 0006)"

    assert shown.is_set is True and shown.value is None and shown.secret is True
    assert TOKEN not in repr(shown)


def test_the_page_says_set_or_not_set_and_offers_a_field_to_replace_and_a_box_to_clear(house, csrf_token):
    app, ids, browsers = house
    before = browsers["Ana"].get("/settings/metadata").get_data(as_text=True)
    post(browsers["Ana"], csrf_token, "metadata", hardcover_token=TOKEN)

    after = browsers["Ana"].get("/settings/metadata").get_data(as_text=True)

    assert "Not set." in before and "clear_hardcover_token" not in before
    assert "Set." in after and "Not set." not in after and 'name="clear_hardcover_token"' in after
    assert 'type="password"' in after and TOKEN not in after and TOKEN not in before


def test_the_secret_is_in_no_response_the_pages_make(house, csrf_token):
    app, ids, browsers = house
    response = post(browsers["Ana"], csrf_token, "metadata", hardcover_token=TOKEN)
    seen = [response.get_data(as_text=True), str(response.headers)]

    for client in browsers.values():
        for path in ("/", "/settings", "/settings/metadata", "/settings/library", "/settings/members", "/account",
                     "/api/v1/openapi.json", "/api/v1/health"):
            seen.append(client.get(path, follow_redirects=True).get_data(as_text=True))
    seen.append(flash_text(browsers["Ana"], "/settings/metadata"))

    assert not [text for text in seen if TOKEN in text]


def test_changing_a_secret_is_recorded_as_changed_and_never_with_a_value(house, csrf_token):
    app, ids, browsers = house
    post(browsers["Ana"], csrf_token, "metadata", hardcover_token=TOKEN)
    post(browsers["Ana"], csrf_token, "metadata", hardcover_token=TOKEN + "-newer")

    with app.app_context(), session_scope(app) as session:
        entities = [entity.attributes for entity in session.scalars(select(Entity).where(Entity.kind == "setting"))]
        items = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items
        everything = str(entities) + repr(items)

    assert entities == [{"setting": "hardcover_token", "redacted": True}] * 2
    assert len(items) == 2 and TOKEN not in everything and "newer" not in everything


def test_leaving_a_secret_blank_changes_nothing_and_clearing_it_forgets_it(house, csrf_token):
    app, ids, browsers = house
    post(browsers["Ana"], csrf_token, "metadata", hardcover_token=TOKEN)

    post(browsers["Ana"], csrf_token, "metadata", hardcover_token="")
    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "hardcover_token") == TOKEN

    post(browsers["Ana"], csrf_token, "metadata", hardcover_token="", clear_hardcover_token="on")
    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "hardcover_token") is None
        assert session.get(SettingRow, "hardcover_token") is None
        assert len(history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items) == 2


def test_test_connection_uses_what_was_typed_else_the_stored_secret(house):
    app, ids, browsers = house

    with app.app_context(), session_scope(app) as session:
        assert service.resolve_secret(session, "hardcover_token", "") is None
        service.change(session, Acting.of(members.find(session, "Ana")), {"hardcover_token": TOKEN})
        assert service.resolve_secret(session, "hardcover_token", "") == TOKEN
        assert service.resolve_secret(session, "hardcover_token", None) == TOKEN
        assert service.resolve_secret(session, "hardcover_token", "  typed-instead ") == "typed-instead"
        assert service.get(session, "hardcover_token") == TOKEN, "trying one out does not save it"


def test_a_secret_that_will_not_do_is_refused_without_repeating_it(house, csrf_token):
    app, ids, browsers = house
    bad = "line one\nline two " + TOKEN

    response = post(browsers["Ana"], csrf_token, "metadata", hardcover_token=bad)
    message = flash_text(browsers["Ana"], "/settings/metadata")

    assert response.status_code == 303
    assert "The setting “Hardcover token” is not a usable value." in message
    assert TOKEN not in message and "line one" not in message
    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "hardcover_token") is None


def test_an_error_page_for_the_secrets_setting_does_not_hold_it_either(house, csrf_token):
    app, ids, browsers = house
    post(browsers["Ana"], csrf_token, "metadata", hardcover_token=TOKEN)

    response = browsers["Sam"].post("/settings/metadata", data={
        "csrf_token": csrf_token(browsers["Sam"], "/account"), "hardcover_token": "x" * 50})

    assert response.status_code == 403 and TOKEN not in response.get_data(as_text=True)


# --- the pages -----------------------------------------------------------------------------------------------------


def test_the_settings_index_lists_each_group_that_has_settings_and_the_members(house):
    app, ids, browsers = house

    page = browsers["Ana"].get("/settings").get_data(as_text=True)

    for slug in ("library", "downloading", "metadata"):
        assert f'href="/settings/{slug}"' in page
    assert 'href="/settings/members"' in page
    assert 'href="/settings/notifications"' in page


def test_a_group_page_is_one_plain_form_with_a_token_and_a_label_for_every_field(house):
    app, ids, browsers = house

    page = browsers["Ana"].get("/settings/downloading").get_data(as_text=True)

    # The header's sign-out, the settings form, and the connection forms (each with its token).
    assert page.count("<form") == page.count('name="csrf_token"') >= 3
    assert page.count("<script") == 2  # the layout's own script and the vendored htmx
    for setting in registry.in_group("downloading"):
        assert f'<label for="setting-{setting.key}">{setting.label}</label>' in page
        assert f'id="setting-{setting.key}"' in page
    assert 'value="24"' in page and 'min="1"' in page
    library = browsers["Ana"].get("/settings/metadata").get_data(as_text=True)
    assert library.count("<form") == library.count('name="csrf_token"') == 2  # the sign-out, and this one form


def test_saving_a_group_page_changes_what_was_posted_and_says_so(house, csrf_token):
    app, ids, browsers = house

    response = post(browsers["Ana"], csrf_token, "downloading", retry_cap="9", stall_timeout_hours="48")

    assert response.status_code == 303 and response.headers["Location"] == "/settings/downloading#flash"
    assert "Saved." in flash_text(browsers["Ana"], "/settings/downloading")
    page = browsers["Ana"].get("/settings/downloading").get_data(as_text=True)
    assert 'id="setting-retry_cap" name="retry_cap" type="number" step="1" min="1" max="100" value="9"' in page
    with app.app_context(), session_scope(app) as session:
        assert (service.get(session, "retry_cap"), service.get(session, "stall_timeout_hours")) == (9, 48)
        assert service.get(session, "max_concurrent_grabs") == 3  # not posted, not touched


def test_saving_what_is_already_there_says_nothing_was_different(house, csrf_token):
    app, ids, browsers = house

    post(browsers["Ana"], csrf_token, "downloading", retry_cap="5")

    assert "Nothing was different, so nothing was changed." in flash_text(browsers["Ana"], "/settings/downloading")


def test_a_bad_field_refuses_the_whole_form_and_shows_why_after_the_redirect(house, csrf_token):
    app, ids, browsers = house

    post(browsers["Ana"], csrf_token, "downloading", retry_cap="9", max_concurrent_grabs="0", seed_ratio="abc")

    page = flash_text(browsers["Ana"], "/settings/downloading")
    assert "must be a number" in page and 'role="alert"' in page
    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "retry_cap") == 5


def test_a_choice_a_number_and_a_text_field_are_all_posted_as_they_are_typed(house, csrf_token):
    app, ids, browsers = house

    post(browsers["Ana"], csrf_token, "library", retention_mode="keep", placement_usenet="hardlink",
         household_language="Français", upload_max_file_gb="1.5", drop_folder="")

    with app.app_context(), session_scope(app) as session:
        assert [service.get(session, key) for key in (
            "retention_mode", "placement_usenet", "household_language", "upload_max_file_gb", "drop_folder")] == [
            "keep", "hardlink", "Français", 1.5, None]


def test_an_on_off_box_that_is_not_ticked_is_posted_as_off(house, csrf_token, temporary_settings):
    temporary_settings(Setting("t_on", Type.BOOL, True, "metadata", "Something on"))
    app, ids, browsers = house

    page = browsers["Ana"].get("/settings/metadata").get_data(as_text=True)
    assert '<input type="checkbox" name="t_on" checked>' in page
    post(browsers["Ana"], csrf_token, "metadata")

    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "t_on") is False


def test_a_group_that_does_not_exist_or_has_no_settings_is_not_found(house, csrf_token):
    app, ids, browsers = house

    assert browsers["Ana"].get("/settings/nowhere").status_code == 404
    assert browsers["Ana"].get("/settings/notifications").status_code == 200  # its own page, not a group
    assert browsers["Ana"].post("/settings/nowhere", data={
        "csrf_token": csrf_token(browsers["Ana"], "/settings")}).status_code == 404


def test_a_plain_member_cannot_open_or_save_a_settings_page(house, csrf_token):
    app, ids, browsers = house

    assert browsers["Sam"].get("/settings").status_code == 403
    assert browsers["Sam"].get("/settings/library").status_code == 403
    response = browsers["Sam"].post("/settings/downloading", data={
        "csrf_token": csrf_token(browsers["Sam"], "/account"), "retry_cap": "99"})

    assert response.status_code == 403
    assert "Only an admin may change household settings." in html.unescape(response.get_data(as_text=True))
    with app.app_context(), session_scope(app) as session:
        assert service.get(session, "retry_cap") == 5


def test_every_settings_form_needs_its_form_token(house):
    app, ids, browsers = house

    assert browsers["Ana"].post("/settings/downloading", data={"retry_cap": "9"}).status_code == 400


def test_the_settings_are_not_part_of_the_api(house):
    app, ids, browsers = house

    document = app.test_client().get("/api/v1/openapi.json").get_json()

    assert not [path for path in document["paths"] if "setting" in path]
    assert app.test_client().get("/api/v1/settings").status_code in (401, 404)


def test_the_new_reason_has_a_status_and_reads_as_a_sentence():
    assert reasons.get("setting_invalid").say({"setting": "Retry cap", "problem": "must be at least 1"}) == (
        "The setting “Retry cap” must be at least 1.")


def test_the_downloading_page_offers_indexers_and_clients_and_says_what_is_not_built_yet(house):
    """#170 said the page offered nothing to add; #199 adds the connections, and the search and download adapters are
    the next tickets, which the page says."""
    app, ids, browsers = house

    downloading = flash_text(browsers["Ana"], "/settings/downloading")

    assert "Add an indexer by hand" in downloading and "Add a download client" in downloading
    assert "SABnzbd takes Usenet downloads and qBittorrent torrents" in downloading
    assert "arrives with the next tickets of retrieval" in " ".join(downloading.split())
    assert "not built yet" not in flash_text(browsers["Ana"], "/settings/library")
    assert "not built yet" not in flash_text(browsers["Ana"], "/settings/metadata")
