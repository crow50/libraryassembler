"""Database utilities built around SQLAlchemy."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from datetime import datetime, timezone

from flask import Flask, current_app, g, has_app_context
from sqlalchemy import DateTime, Engine, MetaData, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator

#: Every constraint gets a name derived from what it constrains, so a migration can drop it on any engine and a
#: later migration can find it. Set before the first table exists, because renaming constraints later is painful.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base class for SQLAlchemy models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UTCDateTime(TypeDecorator):
    """A moment, always stored and returned as an aware UTC datetime, on every engine.

    PostgreSQL keeps the zone and SQLite does not, so a plain ``DateTime(timezone=True)`` returns aware values on
    one and naive on the other. This type refuses a naive datetime going in and gives back UTC coming out.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("a moment must carry its time zone; use datetime.now(timezone.utc)")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


_EXTENSION_KEY = "libraryassembler_database"


def init_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Initialise a SQLAlchemy engine for the provided database URL."""
    parsed = make_url(database_url)
    is_sqlite = parsed.get_backend_name() == "sqlite"
    file_backed = is_sqlite and bool(parsed.database) and parsed.database != ":memory:"
    kwargs: dict[str, Any] = {"echo": echo, "future": True}
    if is_sqlite:
        kwargs["connect_args"] = {"timeout": 30}
    engine = create_engine(database_url, **kwargs)
    if is_sqlite:
        # SQLite ignores foreign keys unless asked, per connection. PostgreSQL always enforces them, so ask, or a
        # test on SQLite would pass on a row the other engine rejects. WAL mode and busy_timeout let the background
        # worker and web requests share one SQLite file without "database is locked" errors (#292).
        event.listen(engine, "connect", lambda conn, rec: _configure_sqlite(conn, file_backed=file_backed))
    return engine


def _configure_sqlite(dbapi_connection: Any, *, file_backed: bool) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    if file_backed:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


def _get_state(app: Flask | None = None) -> dict[str, Any]:
    """Return the database state stored on the Flask application."""

    if app is None:
        if not has_app_context():
            raise RuntimeError(
                "Database access requires an application context. Call ``create_app`` "
                "and use ``app.app_context()`` or pass an explicit ``app`` argument."
            )
        app = current_app._get_current_object()

    state = app.extensions.get(_EXTENSION_KEY)
    if state is None:
        raise RuntimeError("The SQLAlchemy engine has not been initialised for this Flask application.")
    return state


def get_engine(app: Flask | None = None) -> Engine:
    """Return the configured SQLAlchemy engine."""

    return _get_state(app)["engine"]


def init_session_factory(engine: Engine | None = None, *, app: Flask | None = None) -> sessionmaker[Session]:
    """Create a session factory tied to the provided engine."""

    if engine is None:
        engine = get_engine(app)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session_factory(app: Flask | None = None) -> sessionmaker[Session]:
    """Return the configured session factory."""

    return _get_state(app)["session_factory"]


@contextmanager
def session_scope(app: Flask | None = None) -> Iterator[Session]:
    """Provide a transactional scope around a series of operations."""
    factory = get_session_factory(app)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _make_sqlite_file_private(url: str) -> None:
    """Make a new SQLite database file for its owner alone, before SQLite makes it with the umask's idea of one.

    ADR 0006: the database holds secrets in plain text. A file that already exists is left as it is; the start-up
    warning says if it is too open.
    """
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite" or not parsed.database or parsed.database == ":memory:":
        return
    path = Path(parsed.database)
    if path.exists() or not path.parent.is_dir():
        return
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        pass


def init_app(app: Flask) -> None:
    """Configure the Flask app with database helpers."""
    _make_sqlite_file_private(app.config["SQLALCHEMY_DATABASE_URI"])
    engine = init_engine(app.config["SQLALCHEMY_DATABASE_URI"], echo=app.config.get("SQLALCHEMY_ECHO", False))
    factory = init_session_factory(engine)

    app.extensions[_EXTENSION_KEY] = {"engine": engine, "session_factory": factory}

    # Retain backwards compatibility with previous extension keys, if any callers expect them.
    app.extensions["sqlalchemy_engine"] = engine
    app.extensions["sqlalchemy_session_factory"] = factory

    @app.teardown_appcontext
    def cleanup_session(exception: BaseException | None = None) -> None:
        session: Session | None = g.pop("db_session", None)
        if session is None:
            return
        if exception is not None:
            session.rollback()
        else:
            try:
                session.commit()
            except Exception:  # pragma: no cover - defensive cleanup
                session.rollback()
                raise
        session.close()


def get_session() -> Session:
    """Return a request-scoped session, creating one if necessary."""
    if "db_session" not in g:
        factory = get_session_factory()
        g.db_session = factory()
    return g.db_session


def init_db() -> None:
    """Bring the schema to the latest Alembic revision, creating the database if needed.

    Alembic owns the schema (ADR 0004); ``Base.metadata.create_all`` is not used.
    """
    from alembic import command
    from alembic.config import Config

    url = get_engine().url
    if url.get_backend_name() == "sqlite" and url.database:
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with get_engine().begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


__all__ = [
    "Base",
    "NAMING_CONVENTION",
    "UTCDateTime",
    "get_engine",
    "get_session",
    "init_app",
    "init_db",
    "init_engine",
    "init_session_factory",
    "session_scope",
]
