"""CLI entrypoint for libraryassembler."""
from __future__ import annotations

import click

from . import create_app


@click.group()
def cli():
    """LibraryAssembler CLI."""


@cli.command("init-db")
def init_db_command():
    """Bring the database schema up to date."""
    from .database import init_db

    app = create_app()
    with app.app_context():
        init_db()
    click.echo("Database initialised.")


if __name__ == "__main__":
    cli()
