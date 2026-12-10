"""Alembic environment: runs against the engine the application already holds."""
from __future__ import annotations

from alembic import context

from libraryassembler.database import Base

target_metadata = Base.metadata


def run_migrations() -> None:
    connection = context.config.attributes["connection"]
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


run_migrations()
