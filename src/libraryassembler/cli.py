"""CLI entrypoint for libraryassembler."""
from __future__ import annotations

import click

from . import create_app


def _show_version(ctx: click.Context, param: click.Parameter, value: bool) -> None:
    if value and not ctx.resilient_parsing:
        from . import version

        click.echo(version.current().text)
        ctx.exit()


@click.group()
@click.option("--version", is_flag=True, expose_value=False, is_eager=True, callback=_show_version,
              help="Show the running version (the commit's date and short id) and exit.")
def cli():
    """LibraryAssembler CLI."""


@cli.command("stamp-version")
def stamp_version_command():
    """Write the build stamp from the commit being built (GITHUB_SHA in CI, else git). Every build runs this."""
    from . import version

    found = version.stamp()
    if found is None:
        raise click.ClickException("cannot stamp: no commit found (not a git checkout and GITHUB_SHA is not set)")
    click.echo(f"stamped {found.text} into {version.STAMP}")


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
