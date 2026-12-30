"""Behaviour of the session helpers: transactions per scope and per request.

These tests use plain SQL against a throwaway table, so they say nothing about
which models exist and keep working when the prototype tables are replaced.
"""
from __future__ import annotations

import pytest
from libraryassembler.database import get_session, session_scope
from sqlalchemy import text


def _create_notes_table(app):
    with session_scope(app) as session:
        session.execute(text("CREATE TABLE notes (body TEXT NOT NULL)"))


def _notes(app) -> list[str]:
    with session_scope(app) as session:
        return list(session.execute(text("SELECT body FROM notes ORDER BY body")).scalars())


def test_a_scope_commits_its_work_when_it_finishes(make_app):
    app = make_app()
    _create_notes_table(app)

    with session_scope(app) as session:
        session.execute(text("INSERT INTO notes (body) VALUES ('kept')"))

    assert _notes(app) == ["kept"]


def test_a_scope_that_fails_rolls_back_and_lets_the_error_through(make_app):
    app = make_app()
    _create_notes_table(app)

    with pytest.raises(ValueError, match="boom"):
        with session_scope(app) as session:
            session.execute(text("INSERT INTO notes (body) VALUES ('lost')"))
            raise ValueError("boom")

    assert _notes(app) == []


def test_a_failed_scope_does_not_spoil_the_next_one(make_app):
    app = make_app()
    _create_notes_table(app)
    with pytest.raises(ValueError):
        with session_scope(app) as session:
            session.execute(text("INSERT INTO notes (body) VALUES ('lost')"))
            raise ValueError

    with session_scope(app) as session:
        session.execute(text("INSERT INTO notes (body) VALUES ('fine')"))

    assert _notes(app) == ["fine"]


def test_apps_keep_separate_databases(make_app):
    ours = make_app("ours")
    theirs = make_app("theirs")
    _create_notes_table(ours)
    _create_notes_table(theirs)

    with session_scope(ours) as session:
        session.execute(text("INSERT INTO notes (body) VALUES ('ours only')"))

    assert _notes(ours) == ["ours only"]
    assert _notes(theirs) == []


def test_database_access_without_an_application_context_is_refused(make_app):
    make_app()  # an app exists, but none is active

    with pytest.raises(RuntimeError, match="application context"):
        get_session()


def test_work_done_in_a_request_is_committed_when_the_request_ends(make_app, open_routes):
    app = make_app()
    _create_notes_table(app)

    @app.post("/note")
    def add_note():
        get_session().execute(text("INSERT INTO notes (body) VALUES ('from request')"))
        return "", 204

    open_routes(app)
    response = app.test_client().post("/note")

    assert response.status_code == 204
    assert _notes(app) == ["from request"]


def test_work_done_in_a_request_that_fails_is_rolled_back(make_app, open_routes):
    app = make_app()
    _create_notes_table(app)

    @app.post("/note")
    def add_note_then_fail():
        get_session().execute(text("INSERT INTO notes (body) VALUES ('half done')"))
        raise RuntimeError("handler failed")

    with pytest.raises(RuntimeError, match="handler failed"):
        open_routes(app)
        app.test_client().post("/note")

    assert _notes(app) == []


def test_a_request_sees_its_own_uncommitted_work_through_one_session(make_app, open_routes):
    app = make_app()
    _create_notes_table(app)

    @app.get("/count")
    def count_after_insert():
        get_session().execute(text("INSERT INTO notes (body) VALUES ('same session')"))
        count = get_session().execute(text("SELECT count(*) FROM notes")).scalar_one()
        return str(count)

    open_routes(app)
    response = app.test_client().get("/count")

    assert response.get_data(as_text=True) == "1"


def test_init_db_is_run_by_alembic_and_can_be_repeated(make_app):
    from libraryassembler.database import get_engine, init_db
    from sqlalchemy import inspect

    app = make_app("migrated")
    with app.app_context():
        init_db()
        init_db()
        assert "alembic_version" in inspect(get_engine()).get_table_names()


def test_init_db_creates_the_missing_data_directory(tmp_path):
    from libraryassembler import AppConfig, create_app
    from libraryassembler.database import init_db

    db = tmp_path / "not" / "yet" / "there.db"
    app = create_app(AppConfig(database_url=f"sqlite:///{db}", testing=True, secret_key="k"))

    with app.app_context():
        init_db()

    assert db.exists()


def test_sqlite_file_database_uses_wal_mode_and_busy_timeout(tmp_path):
    import threading
    from libraryassembler import AppConfig, create_app
    from libraryassembler.database import get_engine, init_db

    db = tmp_path / "wal.db"
    app = create_app(AppConfig(database_url=f"sqlite:///{db}", testing=True, secret_key="k"))
    try:
        with app.app_context():
            init_db()
        with session_scope(app) as session:
            assert session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            assert session.execute(text("PRAGMA journal_mode")).scalar_one().lower() == "wal"
            assert session.execute(text("PRAGMA busy_timeout")).scalar_one() == 30000
            assert session.execute(text("PRAGMA synchronous")).scalar_one() == 1  # NORMAL

        _create_notes_table(app)
        errors: list[Exception] = []

        def writer(prefix: str) -> None:
            try:
                for i in range(40):
                    with session_scope(app) as session:
                        session.execute(text("INSERT INTO notes (body) VALUES (:b)"), {"b": f"{prefix}-{i}"})
            except Exception as error:  # pragma: no cover - assertion below checks empty
                errors.append(error)

        threads = [threading.Thread(target=writer, args=(f"t{n}",)) for n in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        assert len(_notes(app)) == 120
    finally:
        get_engine(app).dispose()
