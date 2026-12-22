"""Alembic owns the schema (ADR 0004), and its migrations run up on every engine the suite runs on.

``init_db`` jumps to the head. These tests also take each revision on its own, baseline first, because a migration
that works only when run after the others is how portability breaks on the second engine.
"""
from __future__ import annotations

from pathlib import Path

import libraryassembler
import pytest
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from libraryassembler.database import get_engine, init_db
from sqlalchemy import inspect

MIGRATIONS = Path(libraryassembler.__file__).resolve().parent / "migrations"


def _config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    return config


def _revisions_from_the_baseline() -> list[str]:
    return [script.revision for script in reversed(list(ScriptDirectory.from_config(_config()).walk_revisions()))]


def _upgrade(engine, target: str) -> None:
    config = _config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, target)


def _current(engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


@pytest.fixture
def engine(make_app):
    return get_engine(make_app("migrations"))


def test_there_is_one_line_of_migrations_and_the_baseline_is_first():
    scripts = ScriptDirectory.from_config(_config())

    assert len(scripts.get_heads()) == 1
    assert _revisions_from_the_baseline()[0] == "0001"
    assert scripts.get_revision("0001").down_revision is None


def test_a_new_database_starts_with_no_revision(engine):
    assert _current(engine) is None


def test_the_baseline_runs_first_and_on_its_own(engine):
    _upgrade(engine, "0001")

    assert _current(engine) == "0001"
    assert "alembic_version" in inspect(engine).get_table_names()


def test_every_revision_runs_up_one_step_at_a_time(engine):
    for revision in _revisions_from_the_baseline():
        _upgrade(engine, revision)

        assert _current(engine) == revision


def test_upgrading_to_the_head_reaches_the_newest_revision(engine):
    _upgrade(engine, "head")

    assert _current(engine) == ScriptDirectory.from_config(_config()).get_current_head()


def test_running_the_migrations_again_changes_nothing(engine):
    _upgrade(engine, "head")
    tables = sorted(inspect(engine).get_table_names())

    _upgrade(engine, "head")

    assert sorted(inspect(engine).get_table_names()) == tables


def test_init_db_brings_a_new_database_to_the_head(make_app):
    app = make_app("init")
    with app.app_context():
        init_db()

    assert _current(get_engine(app)) == ScriptDirectory.from_config(_config()).get_current_head()
