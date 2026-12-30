"""ADR 0004: the schema and queries are portable, and the suite proves it by running on SQLite and PostgreSQL.

CI runs the whole suite once per engine. This file keeps that honest: a run says which engine it was meant to use
and fails if it quietly used another, and a scan keeps SQLite-only SQL out of the code and the tests.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from libraryassembler.database import get_engine
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
THIS_FILE = Path(__file__).resolve()

# SQL and types that exist only in SQLite. Connection set-up for one engine belongs behind a check of the
# dialect (see database.init_db); if a file really needs one of these, name it in ALLOWED with the reason.
SQLITE_ONLY = {
    "rowid": re.compile(r"\browid\b", re.IGNORECASE),
    "PRAGMA statement": re.compile(r"\bPRAGMA\s+\w+", re.IGNORECASE),
    "AUTOINCREMENT": re.compile(r"\bAUTOINCREMENT\b", re.IGNORECASE),
    "INSERT OR REPLACE/IGNORE": re.compile(r"\bINSERT\s+OR\s+(REPLACE|IGNORE|ROLLBACK|ABORT|FAIL)\b", re.IGNORECASE),
    "WITHOUT ROWID": re.compile(r"\bWITHOUT\s+ROWID\b", re.IGNORECASE),
    "sqlite_master": re.compile(r"\bsqlite_(master|schema|version)\b", re.IGNORECASE),
    "GLOB": re.compile(r"\bGLOB\b"),
    # SQLite's date functions, as SQL text or through func. Python's own datetime.strftime is not one of them.
    "strftime / datetime('now')": re.compile(
        r"(?<![.\w])strftime\s*\(|\bfunc\.strftime\b|(?<![.\w])datetime\s*\(\s*'now'", re.IGNORECASE
    ),
    "SQLite dialect import": re.compile(r"dialects(\.|\s+import\s+)sqlite|sqlalchemy\.dialects import sqlite"),
}
ALLOWED: dict[str, set[str]] = {
    # SQLite needs foreign keys, WAL mode and busy_timeout configured per connection; PostgreSQL does not (#292).
    "src/libraryassembler/database.py": {"PRAGMA statement"},
    "tests/test_database.py": {"PRAGMA statement"},
    # The backup command copies a SQLite file with SQLite's online backup and checks the copy with SQLite's own
    # integrity check. It runs only for a SQLite database; on PostgreSQL it tells you to use pg_dump (#122).
    "src/libraryassembler/backup.py": {"PRAGMA statement"},
    "tests/test_backup.py": {"PRAGMA statement"},
}  # relative path -> names from SQLITE_ONLY that file may use


def _checked_files() -> list[Path]:
    files = list((ROOT / "src").rglob("*.py")) + list((ROOT / "src").rglob("*.mako"))
    files += (ROOT / "tests").rglob("*.py")
    return sorted(path for path in files if path.resolve() != THIS_FILE)


def sqlite_only_uses(source: str) -> list[str]:
    """The names from SQLITE_ONLY that ``source`` uses."""
    return [name for name, pattern in SQLITE_ONLY.items() if pattern.search(source)]


def test_the_suite_runs_on_the_engine_it_was_asked_to(app, expected_database):
    # CI sets LIBRARYASSEMBLER_EXPECT_DATABASE per matrix leg, so a PostgreSQL leg that lost its database URL
    # fails here instead of passing on SQLite.
    assert get_engine(app).dialect.name == expected_database


def test_the_test_database_is_the_server_the_run_names(app, expected_database):
    with get_engine(app).connect() as connection:
        if expected_database == "postgresql":
            assert "PostgreSQL" in connection.execute(text("SELECT version()")).scalar_one()
        else:
            assert re.fullmatch(r"\d+\.\d+\.\d+", connection.execute(text("SELECT sqlite_version()")).scalar_one())


def test_the_scan_has_files_to_look_at():
    names = {path.name for path in _checked_files()}

    assert {"database.py", "0001_baseline.py", "test_database.py", "conftest.py"} <= names


@pytest.mark.parametrize(
    "source, name",
    [
        ("SELECT body FROM notes ORDER BY rowid", "rowid"),
        ("session.execute(text('PRAGMA foreign_keys=ON'))", "PRAGMA statement"),
        ("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT)", "AUTOINCREMENT"),
        ("INSERT OR REPLACE INTO t VALUES (1)", "INSERT OR REPLACE/IGNORE"),
        ("CREATE TABLE t (a) WITHOUT ROWID", "WITHOUT ROWID"),
        ("SELECT name FROM sqlite_master", "sqlite_master"),
        ("SELECT sqlite_version()", "sqlite_master"),
        ("WHERE path GLOB '*.epub'", "GLOB"),
        ("SELECT strftime('%Y', added)", "strftime / datetime('now')"),
        ("func.strftime('%Y', Copy.added)", "strftime / datetime('now')"),
        ("DEFAULT (datetime('now'))", "strftime / datetime('now')"),
        ("from sqlalchemy.dialects.sqlite import JSON", "SQLite dialect import"),
        ("from sqlalchemy.dialects import sqlite", "SQLite dialect import"),
    ],
)
def test_the_scan_recognises_sqlite_only_sql(source, name):
    assert name in sqlite_only_uses(source)


@pytest.mark.parametrize(
    "source",
    [
        "# pragma: no cover",
        "moment.strftime('%Y-%m-%d %H:%M UTC')",
        "datetime.now(timezone.utc)",
        "SELECT body FROM notes ORDER BY body",
        "url.get_backend_name() == 'sqlite'",
        "database_url=f'sqlite:///{path}'",
        "CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL)",
        "sa.Column('id', sa.Integer, primary_key=True)",
    ],
)
def test_the_scan_leaves_portable_code_alone(source):
    assert sqlite_only_uses(source) == []


def test_no_code_or_test_uses_sqlite_only_sql_or_types():
    found = {}
    for path in _checked_files():
        relative = str(path.relative_to(ROOT))
        uses = [name for name in sqlite_only_uses(path.read_text(encoding="utf-8"))
                if name not in ALLOWED.get(relative, set())]
        if uses:
            found[relative] = uses

    assert found == {}, "SQLite-only SQL breaks ADR 0004's portability; use portable SQL or SQLAlchemy constructs"
