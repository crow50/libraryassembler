# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""Backups from Settings (#267, ADR 0006 as amended): Back up now and a schedule run the command's routine, the newest N are
kept, a failed scheduled backup is told to the notification targets and shown, only admins may, and no route gives a
backup out."""
from __future__ import annotations

import stat
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import backups, workers
from libraryassembler.database import session_scope
from libraryassembler.members import Acting, Role
from libraryassembler.notifications import sender, service as notifications
from libraryassembler.notifications.models import Message
from libraryassembler.provenance import Activity
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings
from sqlalchemy import select

from test_backup import PASSWORD, library

ADMIN = Acting.command_line()
MEMBER = Acting(Actor.member(5, "Sam"), Role.MEMBER, Through.WEB, 5)
T0 = datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc)


def at(**delta):
    return T0 + timedelta(**delta)


def test_back_up_now_makes_a_private_backup_in_the_default_folder_and_remembers_and_records_it(library):
    home, app, config = library
    with app.app_context(), session_scope(app) as session:
        done = backups.run(session, ADMIN, config, now=T0)
        listed = backups.listing(session, config)
        ok, error = backups.last(session)
        recorded = [row.kind for row in session.scalars(select(Activity))]

    assert done.folder.parent == home / "backups" and sorted(name for name, _ in done.files) == [
        "config.toml", "libraryassembler.db", "session.key"]
    assert stat.S_IMODE(done.folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((done.folder / "session.key").stat().st_mode) == 0o600
    assert [one.name for one in listed] == [done.folder.name] and ok == T0.isoformat() and error is None
    assert "backup_made" in recorded


def test_a_member_cannot_start_a_backup_or_change_where_they_go(library):
    home, app, config = library
    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal) as refused:
            backups.run(session, MEMBER, config, now=T0)
        with pytest.raises(Refusal):
            settings.change(session, MEMBER, {"backup_schedule": "daily"})
        assert backups.listing(session, config) == []
    assert refused.value.code == "role_admin_only" and not (home / "backups").exists()


def test_only_the_newest_n_are_kept_and_only_what_the_library_made_is_removed(library, tmp_path):
    home, app, config = library
    elsewhere = tmp_path / "far"
    with app.app_context(), session_scope(app) as session:
        settings.change(session, ADMIN, {"backup_folder": str(elsewhere), "backup_keep": 2})
        (elsewhere).mkdir(parents=True, exist_ok=True)
        (elsewhere / "my-own-notes").mkdir()
        odd = elsewhere / "libraryassembler-backup-20200101-000000"
        odd.mkdir()
        (odd / "something-else.txt").write_text("not ours to delete")
        for seconds in (0, 1, 2, 3):
            backups.run(session, ADMIN, config, now=at(seconds=seconds))
        names = [one.name for one in backups.listing(session, config)]

    assert names[:2] == ["libraryassembler-backup-20261228-030003", "libraryassembler-backup-20261228-030002"]
    assert names[2:] == [odd.name] and len(names) == 3  # the two older of ours went; the odd folder is not ours
    assert (elsewhere / "my-own-notes").is_dir()
    assert (odd / "something-else.txt").read_text() == "not ours to delete"  # a folder with a stranger's file stays


def test_the_schedule_is_off_to_begin_with_and_daily_or_weekly_runs_when_the_last_good_one_is_old_enough(library):
    home, app, config = library
    with app.app_context(), session_scope(app) as session:
        assert backups.due(session, T0) is False  # off
        settings.change(session, ADMIN, {"backup_schedule": "daily"})
        assert backups.due(session, T0) is True  # never made
        backups.run(session, ADMIN, config, now=T0)
        assert backups.due(session, at(hours=23)) is False and backups.due(session, at(hours=24)) is True
        settings.change(session, ADMIN, {"backup_schedule": "weekly"})
        assert backups.due(session, at(days=6)) is False and backups.due(session, at(days=7)) is True


def test_a_failed_scheduled_backup_is_shown_told_to_the_targets_and_not_tried_again_for_hours(library, tmp_path):
    home, app, config = library
    sent = []
    sender.use(lambda address, title, body: sent.append((title, body)))
    try:
        blocked = tmp_path / "file-not-folder"
        blocked.write_text("in the way")
        with app.app_context(), session_scope(app) as session:
            notifications.add_target(session, ADMIN, name="Phone", address="json://notify.example/x")
            settings.change(session, ADMIN, {"backup_folder": str(blocked / "inside"), "backup_schedule": "daily"})
        with app.app_context(), session_scope(app) as session:
            assert backups.due(session, T0)
            with pytest.raises(Refusal) as failed:
                backups.run(session, ADMIN, config, scheduled=True, now=T0)
            session.commit()
            ok, error = backups.last(session)
            queued = session.scalars(select(Message)).all()
            assert backups.due(session, at(hours=1)) is False and backups.due(session, at(hours=7)) is True
    finally:
        sender.use(None)
    assert failed.value.code == "backup_failed" and ok is None and error
    assert [message.title for message in queued] == ["The scheduled backup failed"]
    assert queued[0].event == "needs_attention"


def test_the_worker_runs_a_due_backup_and_keeps_the_failure_note_when_it_fails(library, tmp_path):
    home, app, config = library
    with app.app_context(), session_scope(app) as session:
        settings.change(session, ADMIN, {"backup_schedule": "daily"})
    assert workers._backup(app, T0, workers.identify.library_acting(Through.BACKGROUND)) == 1
    assert workers._backup(app, at(hours=1), workers.identify.library_acting(Through.BACKGROUND)) == 0  # not due
    with app.app_context(), session_scope(app) as session:
        blocked = tmp_path / "blocker"
        blocked.write_text("x")
        settings.change(session, ADMIN, {"backup_folder": str(blocked / "no")})
    assert workers._backup(app, at(days=2), workers.identify.library_acting(Through.BACKGROUND)) == 0
    with app.app_context(), session_scope(app) as session:
        assert backups.last(session)[1]  # the failure was kept, not rolled back with the refusal


def test_the_system_page_has_the_button_the_list_and_never_a_way_to_download_one(library, add_member, sign_in, csrf_token):
    home, app, config = library
    add_member(app, "Sam", role="member")
    ana, sam = app.test_client(), app.test_client()
    assert sign_in(ana, "Ana", PASSWORD).status_code == 303 and sign_in(sam, "Sam").status_code == 303

    page = ana.get("/settings/system").get_data(as_text=True)
    assert "Back up now" in page and "never offered for download" in page and "No backup has been made yet." in page
    done = ana.post("/settings/system/backup", data={"csrf_token": csrf_token(ana, "/settings/system")})
    assert done.status_code == 303
    shown = ana.get("/settings/system").get_data(as_text=True)
    assert "libraryassembler-backup-" in shown and "The last good backup was made" in shown
    assert sam.post("/settings/system/backup", data={"csrf_token": csrf_token(sam, "/")}).status_code in (302, 303, 403)
    assert len(list((home / "backups").iterdir())) == 1  # the member's attempt made nothing

    rules = [(rule.rule, sorted(rule.methods - {"HEAD", "OPTIONS"})) for rule in app.url_map.iter_rules()
             if "backup" in rule.rule]
    assert rules == [("/settings/system/backup", ["POST"])]  # nothing serves a backup file
    document = app.test_client().get("/api/v1/openapi.json").get_json()
    assert not [path for path in document["paths"] if "backup" in path]
    from libraryassembler.mcp_server import tools

    assert not [name for name in (*tools.READ_TOOLS, *tools.WRITE_TOOLS) if "backup" in name]


def test_the_restore_document_mentions_the_button_and_the_schedule():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "docs" / "restore.md").read_text(encoding="utf-8")
    assert "Back up now" in text and "schedule" in text
