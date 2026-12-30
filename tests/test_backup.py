"""The backup command and the restore steps (#122, ADR 0006, spec 4.2).

The ticket's test: a backup is made while writes happen, restored into a fresh data directory, and the library starts
and reads the same data. Around it: what is in a backup, who can read it, PostgreSQL, and what is refused.
"""
from __future__ import annotations

import shutil
import sqlite3
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from click.testing import CliRunner
from libraryassembler import AppConfig, create_app
from libraryassembler import cli as cli_module
from libraryassembler.backup import BackupError, make_backup
from libraryassembler.database import get_engine, init_db, session_scope
from libraryassembler.members import Acting, passwords, service as members
from libraryassembler.settings import service as settings

PASSWORD = "correct horse battery staple"
FAST = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
DOCS = Path(__file__).resolve().parents[1] / "docs" / "restore.md"


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in ("SECRET_KEY", "DATABASE_URL", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def library(tmp_path, monkeypatch):
    """A running library's data directory: Ana, a setting, and an app on it. Yields (home, app, config)."""
    home = tmp_path / "live"
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(home))
    config = AppConfig.load()
    app = create_app(config)
    app.config["PASSWORD_HASH_PARAMS"] = FAST
    with app.app_context():
        init_db()
        with session_scope(app) as session, app.test_request_context():
            members.create_member(session, Acting.command_line(), name="Ana", role="admin",
                                  password_hash=passwords.hash_password(PASSWORD))
            settings.change(session, Acting.command_line(), {"retry_cap": 8, "household_language": "Português"})
    yield home, app, config
    get_engine(app).dispose()


# --- what a backup is ---------------------------------------------------------------------------------------------


def test_a_backup_is_a_new_folder_with_the_database_the_config_and_the_key(library, tmp_path):
    home, app, config = library

    result = make_backup(config, tmp_path / "backups", datetime(2026, 12, 23, 9, 15, 0, tzinfo=timezone.utc))

    assert result.folder == tmp_path / "backups" / "libraryassembler-backup-20261223-091500"
    assert sorted(name for name, size in result.files) == ["config.toml", "libraryassembler.db", "session.key"]
    assert all(size > 0 for name, size in result.files) and result.database_note is None
    assert (result.folder / "config.toml").read_bytes() == (home / "config.toml").read_bytes()
    assert (result.folder / "session.key").read_bytes() == (home / "session.key").read_bytes()


def test_everything_made_is_for_its_owner_alone_even_with_a_loose_umask(library, tmp_path):
    import os

    home, app, config = library
    previous = os.umask(0o000)
    try:
        result = make_backup(config, tmp_path / "new" / "backups")
    finally:
        os.umask(previous)

    assert mode(tmp_path / "new" / "backups") == 0o700 and mode(result.folder) == 0o700
    assert [mode(path) for path in sorted(result.folder.iterdir())] == [0o600] * 3


def test_the_copy_of_the_database_is_whole_and_the_original_is_untouched(library, tmp_path):
    home, app, config = library
    before = (home / "libraryassembler.db").read_bytes()

    result = make_backup(config, tmp_path / "backups")

    with sqlite3.connect(result.folder / "libraryassembler.db") as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copy.execute("select name from member").fetchall() == [("Ana",)]
        assert copy.execute("select count(*) from setting").fetchone() == (2,)
    assert (home / "libraryassembler.db").read_bytes() == before


def test_a_wal_database_backs_up_cleanly_even_after_all_connections_close(library, tmp_path):
    home, app, config = library
    get_engine(app).dispose()

    result = make_backup(config, tmp_path / "backups")

    with sqlite3.connect(result.folder / "libraryassembler.db") as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copy.execute("select name from member").fetchall() == [("Ana",)]


def test_each_backup_is_a_folder_of_its_own(library, tmp_path):
    home, app, config = library

    first = make_backup(config, tmp_path / "b", datetime(2026, 12, 23, 9, 0, 0, tzinfo=timezone.utc))
    second = make_backup(config, tmp_path / "b", datetime(2026, 12, 23, 9, 0, 1, tzinfo=timezone.utc))

    assert first.folder != second.folder and first.folder.exists() and second.folder.exists()


def test_two_backups_in_one_second_do_not_overwrite_each_other(library, tmp_path):
    home, app, config = library
    moment = datetime(2026, 12, 23, 9, 0, 0, tzinfo=timezone.utc)
    make_backup(config, tmp_path / "b", moment)

    with pytest.raises(BackupError, match="already exists"):
        make_backup(config, tmp_path / "b", moment)


# --- while the library is written to ------------------------------------------------------------------------------


def test_a_backup_made_while_writes_happen_is_a_consistent_snapshot(library, tmp_path):
    home, app, config = library
    database = home / "libraryassembler.db"
    with sqlite3.connect(database) as setup:
        setup.execute("create table noise (n integer primary key, twin integer not null)")
    stop = threading.Event()
    written = []

    def writer():
        connection = sqlite3.connect(database, timeout=30, isolation_level=None)
        n = 0
        while not stop.is_set():
            n += 1
            connection.execute("begin")
            connection.execute("insert into noise (n, twin) values (?, ?)", (n, n))
            connection.execute("insert into noise (n, twin) values (?, ?)", (-n, n))  # two rows or none: one change
            connection.execute("commit")
            written.append(n)
        connection.close()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while len(written) < 50 and time.monotonic() < deadline:
            time.sleep(0.01)
        result = make_backup(config, tmp_path / "backups")
        during = len(written)
        time.sleep(0.05)
    finally:
        stop.set()
        thread.join()

    with sqlite3.connect(result.folder / "libraryassembler.db") as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        rows = copy.execute("select n, twin from noise").fetchall()
    positives = sorted(n for n, twin in rows if n > 0)
    negatives = sorted(-n for n, twin in rows if n < 0)
    assert positives == negatives, "a change is in the backup whole or not at all"
    assert positives == list(range(1, len(positives) + 1)), "no change is missing from the middle"
    assert 50 <= len(positives) <= len(written) and during >= 50


def test_a_backup_while_writes_happen_restores_into_a_fresh_data_directory_and_the_library_reads_the_same_data(
        library, tmp_path, monkeypatch, sign_in):
    home, app, config = library
    database = home / "libraryassembler.db"
    stop = threading.Event()

    def writer():
        connection = sqlite3.connect(database, timeout=30, isolation_level=None)
        n = 0
        while not stop.is_set():
            n += 1
            connection.execute("insert into setting (key, value, updated_at) values (?, '1', '2026-12-23 00:00:00')",
                               (f"noise_{n}",))
        connection.close()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        time.sleep(0.2)
        result = make_backup(config, tmp_path / "backups")
    finally:
        stop.set()
        thread.join()
    signed_in = app.test_client()
    sign_in(signed_in, "Ana")
    cookie = signed_in.get_cookie("libraryassembler_session").value

    # The restore, as docs/restore.md says: a fresh private directory and three files copied into it.
    fresh = tmp_path / "restored"
    fresh.mkdir(mode=0o700)
    for name in ("libraryassembler.db", "config.toml", "session.key"):
        shutil.copy2(result.folder / name, fresh / name)
        (fresh / name).chmod(0o600)
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(fresh))
    restored_config = AppConfig.load()
    restored = create_app(restored_config)
    restored.config["PASSWORD_HASH_PARAMS"] = FAST

    with restored.app_context(), session_scope(restored) as session:
        assert restored_config.database_url == f"sqlite:///{fresh.resolve() / 'libraryassembler.db'}"
        assert [member.name for member in members.members(session)] == ["Ana"]
        assert settings.get(session, "retry_cap") == 8 and settings.get(session, "household_language") == "Português"
        assert members.has_admin(session) is True
    client = restored.test_client()
    client.set_cookie("libraryassembler_session", cookie)
    assert client.get("/").status_code == 200, "signed in across the restore: the session key came with the backup"
    fresh_browser = restored.test_client()
    assert sign_in(fresh_browser, "Ana").headers["Location"] == "/", "the same password"
    assert fresh_browser.get("/setup").status_code == 404, "no setup page: the library already has an admin"
    get_engine(restored).dispose()


# --- PostgreSQL ---------------------------------------------------------------------------------------------------


def test_on_postgresql_the_command_says_to_use_the_dump_tool_and_still_copies_config_and_key(tmp_path, monkeypatch):
    home = tmp_path / "pg"
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(home))
    AppConfig.load()
    (home / "config.toml").write_text('database_url = "postgresql+psycopg://house:pw@db.local:5433/library"\n')
    (home / "config.toml").chmod(0o600)
    config = AppConfig.load()

    result = make_backup(config, tmp_path / "backups")

    assert sorted(name for name, size in result.files) == ["config.toml", "session.key"]
    assert "pg_dump -h db.local -p 5433 -U house -Fc library > libraryassembler.dump" in result.database_note
    assert "house:pw" not in result.database_note and ":pw@" not in result.database_note
    assert "config.toml and the session key were copied" in result.database_note


def test_the_postgresql_note_never_holds_the_password():
    from libraryassembler.backup import _postgresql_note

    assert "s3cret" not in _postgresql_note("postgresql+psycopg://house:s3cret@db.local/library")


# --- what is refused ----------------------------------------------------------------------------------------------


def test_a_missing_database_is_refused_with_the_path(library, tmp_path):
    home, app, config = library
    (home / "libraryassembler.db").unlink()

    with pytest.raises(BackupError, match=r"There is no database at .*libraryassembler\.db"):
        make_backup(config, tmp_path / "backups")


def test_a_missing_key_file_says_the_backup_is_incomplete(library, tmp_path):
    home, app, config = library
    (home / "session.key").unlink()

    with pytest.raises(BackupError, match=r"session\.key is missing.*incomplete"):
        make_backup(config, tmp_path / "backups")


def test_a_configuration_that_is_not_from_a_data_directory_has_nothing_to_back_up(tmp_path):
    with pytest.raises(BackupError, match="nothing to back up"):
        make_backup(AppConfig(database_url="sqlite:///:memory:"), tmp_path / "backups")


# --- the command --------------------------------------------------------------------------------------------------


def test_the_command_makes_a_backup_and_says_what_is_in_it_and_that_it_holds_secrets(library, tmp_path):
    home, app, config = library

    result = CliRunner().invoke(cli_module.cli, ["backup", str(tmp_path / "backups")])

    assert result.exit_code == 0, result.output
    assert "Backup made in " in result.output and "libraryassembler.db" in result.output
    assert "config.toml" in result.output and "session.key" in result.output
    assert "every secret in plain text" in result.output and "docs/restore.md" in result.output
    assert len(list((tmp_path / "backups").iterdir())) == 1


def test_the_command_works_with_the_library_running_on_the_same_database(library, tmp_path, sign_in):
    home, app, config = library
    client = app.test_client()
    assert sign_in(client, "Ana").status_code == 303

    result = CliRunner().invoke(cli_module.cli, ["backup", str(tmp_path / "backups")])

    assert result.exit_code == 0 and client.get("/").status_code == 200


def test_the_command_prints_the_postgresql_advice(tmp_path, monkeypatch):
    home = tmp_path / "pg"
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(home))
    AppConfig.load()
    (home / "config.toml").write_text('database_url = "postgresql+psycopg://u:p@db/library"\n')
    (home / "config.toml").chmod(0o600)

    result = CliRunner().invoke(cli_module.cli, ["backup", str(tmp_path / "backups")])

    assert result.exit_code == 0 and "pg_dump" in result.output and "-Fc library" in result.output


def test_the_command_names_what_is_wrong_without_a_traceback(library, tmp_path):
    home, app, config = library
    (home / "libraryassembler.db").unlink()

    result = CliRunner().invoke(cli_module.cli, ["backup", str(tmp_path / "backups")])

    assert result.exit_code == 1 and "There is no database at" in result.output and "Traceback" not in result.output


def test_the_command_is_listed_in_the_help():
    assert "backup" in CliRunner().invoke(cli_module.cli, ["--help"]).output


# --- the documents ----------------------------------------------------------------------------------------------


def test_the_restore_document_names_the_command_the_three_files_and_the_secrets_warning():
    text = DOCS.read_text(encoding="utf-8")

    for needle in ("libraryassembler backup", "libraryassembler.db", "config.toml", "session.key", "plain text",
                   "before the first start", "install -m 600", "pg_dump", "pg_restore", "mkdir -m 700"):
        assert needle in text, needle
    assert "slice 2" not in text, "the stub's promise of steps to come is gone: the steps are here"
