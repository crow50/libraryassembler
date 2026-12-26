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
from sqlalchemy.exc import IntegrityError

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


def test_a_library_that_already_has_media_migrates_to_the_head_with_every_row_kept(engine):
    """Alembic's batch mode rebuilds a SQLite table with ``DROP TABLE``, which the database refuses while a row refers
    to it: 0014 failed on the household's real library, and an empty test database never showed it."""
    from sqlalchemy import text

    _upgrade(engine, "0013")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO media (id, kind, title, title_key, authors, wanted, unverified, created_at) "
            "VALUES (1, 'book', 'Dune', 'dune', 'Frank Herbert', FALSE, TRUE, '2026-12-25 10:00:00+00:00'), "
            "(2, 'book', 'Emma', 'emma', 'Jane Austen', FALSE, TRUE, '2026-12-25 10:00:00+00:00')"))
        connection.execute(text(
            "INSERT INTO identifier (media_id, scheme, value, created_at) "
            "VALUES (1, 'asin', 'B000000001', '2026-12-25 10:00:00+00:00')"))
        connection.execute(text(
            "INSERT INTO copy (media_id, format, state, added_at) VALUES (1, 'epub', 'organized', "
            "'2026-12-25 10:00:00+00:00')"))

    _upgrade(engine, "head")

    with engine.connect() as connection:
        assert connection.execute(text("SELECT id, title, merged_into_id FROM media ORDER BY id")).all() == [
            (1, "Dune", None), (2, "Emma", None)]
        assert connection.execute(text("SELECT media_id FROM identifier")).scalars().all() == [1]
        assert connection.execute(text("SELECT media_id FROM copy")).scalars().all() == [1]
        connection.rollback()
    with engine.begin() as connection:  # and the new column is a foreign key that works
        connection.execute(text("UPDATE media SET merged_into_id = 2 WHERE id = 1"))
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(text("UPDATE media SET merged_into_id = 99 WHERE id = 2"))


def test_a_library_with_media_and_series_gets_the_work_and_series_key_columns_with_every_row_kept(engine):
    """0019 adds plain nullable columns to media and series: no table is rebuilt, so rows that refer to them stay."""
    from sqlalchemy import text

    _upgrade(engine, "0018")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO media (id, kind, title, title_key, authors, wanted, unverified, created_at) "
            "VALUES (1, 'book', 'Dune', 'dune', 'Frank Herbert', FALSE, TRUE, '2026-12-25 10:00:00+00:00')"))
        connection.execute(text("INSERT INTO series (id, name, name_key, created_at) "
                                "VALUES (1, 'Dune', 'dune', '2026-12-25 10:00:00+00:00')"))
        connection.execute(text(
            "INSERT INTO series_membership (media_id, series_id, position, is_primary, created_at) "
            "VALUES (1, 1, 1, TRUE, '2026-12-25 10:00:00+00:00')"))
        connection.execute(text("INSERT INTO copy (media_id, format, state, added_at) VALUES (1, 'epub', "
                                "'organized', '2026-12-25 10:00:00+00:00')"))

    _upgrade(engine, "head")

    with engine.begin() as connection:
        assert connection.execute(text("SELECT id, work FROM media")).all() == [(1, None)]
        assert connection.execute(text("SELECT id, openlibrary_key FROM series")).all() == [(1, None)]
        assert connection.execute(text("SELECT media_id FROM series_membership")).scalars().all() == [1]
        assert connection.execute(text("SELECT media_id FROM copy")).scalars().all() == [1]
        connection.execute(text("UPDATE series SET openlibrary_key = 'OL1L' WHERE id = 1"))
    with pytest.raises(IntegrityError):  # a series key names one series
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO series (name, name_key, openlibrary_key, created_at) "
                                    "VALUES ('Other', 'other', 'OL1L', '2026-12-25 10:00:00+00:00')"))
