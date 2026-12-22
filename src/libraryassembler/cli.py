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


@cli.command("serve")
@click.option(
    "--workers",
    type=click.IntRange(min=1),
    default=None,
    help="Always 1: the background loops run inside the server, so more workers would run each twice (ADR 0004).",
)
def serve_command(workers: int | None):
    """Start the server: the web pages, the API and the MCP path on one port, in one process."""
    from .server import SingleWorkerRequired, requested_workers, serve

    try:
        serve(workers=requested_workers(workers))
    except SingleWorkerRequired as error:
        raise click.UsageError(str(error)) from error


if __name__ == "__main__":
    cli()
