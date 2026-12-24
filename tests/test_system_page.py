"""Settings > System: the configuration read-only, the running version, warnings, backup (#120, spec section 5).

The ticket's tests: an admin sees the page with the config values and the stamped version; a plain member cannot
open it.
"""
from __future__ import annotations

import html

import pytest
from libraryassembler import AppConfig, create_app, system, version
from libraryassembler.config import AppConfig as Config
from libraryassembler.database import get_engine, init_db
from libraryassembler.version import Version


@pytest.fixture(autouse=True)
def known_version(monkeypatch):
    monkeypatch.setattr(version, "current", lambda: Version("2026-12-22", "6bb7fae"))


@pytest.fixture
def loaded(tmp_path, monkeypatch, add_member, sign_in):
    """A library started from a config.toml: Ana (admin) and Sam (member), each signed in."""
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "data"))
    (tmp_path / "data").mkdir(mode=0o700)
    (tmp_path / "data" / "config.toml").write_text(
        'database_url = "postgresql+psycopg://house:hunter2-secret@db.local/library"\n'
        'host = "100.64.0.9"\nport = 8800\nlog_level = "debug"\nbase_url = "https://home.example/library"\n'
        'trusted_proxies = ["10.0.0.5", "10.1.0.0/24"]\nproxy_header = "X-Authentik-Username"\n')
    (tmp_path / "data" / "config.toml").chmod(0o600)
    config = AppConfig.load()
    # The page is about the file; the tests use a SQLite database of their own so that they can sign in.
    config.database_url = f"sqlite:///{tmp_path / 'test.db'}"
    app = create_app(config)
    with app.app_context():
        init_db()
    app.config["PASSWORD_HASH_PARAMS"] = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    clients = {}
    for name in ("Ana", "Sam"):
        clients[name] = app.test_client()
        assert sign_in(clients[name], name).status_code == 303
    yield app, clients, config
    get_engine(app).dispose()


def test_an_admin_sees_the_configuration_as_it_was_read(loaded):
    app, clients, config = loaded

    page = html.unescape(clients["Ana"].get("/settings/system").get_data(as_text=True))

    for text in ("100.64.0.9", "8800", "debug", "https://home.example/library", "10.0.0.5, 10.1.0.0/24",
                 "X-Authentik-Username"):
        assert text in page, text
    assert str(config.home / "config.toml") in page


def test_an_admin_sees_the_running_version_with_its_date_and_commit(loaded):
    app, clients, config = loaded

    page = clients["Ana"].get("/settings/system").get_data(as_text=True)

    assert '<p id="running-version"><strong>2026-12-22 (6bb7fae)</strong></p>' in page
    assert "<dt>Build date</dt><dd>2026-12-22" in page and "<code>6bb7fae</code>" in page


def test_the_footer_keeps_the_short_form_on_every_page_including_this_one(loaded):
    app, clients, config = loaded

    for path in ("/", "/settings/system"):
        page = clients["Ana"].get(path).get_data(as_text=True)
        assert '<footer class="build-info"><small>Version 2026-12-22 (6bb7fae)</small></footer>' in page


def test_the_database_password_is_never_shown(loaded):
    app, clients, config = loaded
    entries = system.describe(Config(database_url="postgresql+psycopg://house:hunter2-secret@db.local/library"))

    assert "hunter2-secret" not in str(entries) and "***" in entries.entries[0].value
    assert "hunter2-secret" not in clients["Ana"].get("/settings/system").get_data(as_text=True)


def test_the_page_says_the_file_is_edited_by_hand_and_has_no_form_that_changes_it(loaded):
    app, clients, config = loaded

    page = clients["Ana"].get("/settings/system").get_data(as_text=True)

    assert "edited by hand" in page and "this page cannot change it" in page
    # The header's sign-out, and the System settings (the API switch): neither posts any of the file's keys.
    assert page.count("<form") == 2
    for key in ("database_url", "host", "port", "log_level", "base_url", "trusted_proxies", "proxy_header"):
        assert f'name="{key}"' not in page


def test_the_page_says_where_the_backup_and_restore_docs_are_and_how_to_back_up(loaded):
    app, clients, config = loaded

    page = clients["Ana"].get("/settings/system").get_data(as_text=True)

    assert "libraryassembler backup DIRECTORY" in page and "docs/restore.md" in page
    assert "plain text" in page


def test_a_data_directory_that_others_can_read_is_warned_about_on_the_page(loaded):
    app, clients, config = loaded
    (config.home / "config.toml").chmod(0o644)

    page = html.unescape(clients["Ana"].get("/settings/system").get_data(as_text=True))

    assert 'id="warnings"' in page and f"{config.home / 'config.toml'} can be read by other users" in page


def test_a_private_data_directory_has_no_warning_section(loaded):
    app, clients, config = loaded

    assert 'id="warnings"' not in clients["Ana"].get("/settings/system").get_data(as_text=True)


def test_a_plain_member_cannot_open_the_page(loaded):
    app, clients, config = loaded

    response = clients["Sam"].get("/settings/system")

    assert response.status_code == 403
    assert "100.64.0.9" not in response.get_data(as_text=True)
    assert "Build date" not in response.get_data(as_text=True)


def test_somebody_signed_out_is_sent_to_sign_in(loaded):
    app, clients, config = loaded

    assert app.test_client().get("/settings/system").status_code == 303


def test_the_settings_index_links_to_it(loaded):
    app, clients, config = loaded

    assert 'href="/settings/system"' in clients["Ana"].get("/settings").get_data(as_text=True)


def test_a_library_built_in_code_says_so_instead_of_naming_a_file(make_ready_app, add_member, sign_in):
    app = make_ready_app("incode")
    add_member(app, "Ana", role="admin")
    client = app.test_client()
    sign_in(client, "Ana")

    page = client.get("/settings/system").get_data(as_text=True)

    assert "built in code" in page and 'id="warnings"' not in page


def test_describe_lists_every_key_of_the_file_in_order():
    info = system.describe(Config(trusted_proxies=("10.0.0.5",)))

    keys = [entry.key for entry in info.entries]
    assert keys == ["database_url", "host", "port", "log_level", "base_url", "trusted_proxies", "proxy_header"]
    assert info.config_path is None and info.problems == ()
