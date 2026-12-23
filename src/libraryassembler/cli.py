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


@cli.command("reset-password")
@click.argument("name")
def reset_password_command(name: str):
    """Set a member's password from the command line, with no admin signed in.

    For a locked-out sole admin (spec 4.1): whoever can run this has the data directory already. The member is
    signed out everywhere. The new password is asked for twice and is not echoed.
    """
    from .database import session_scope
    from .members import Acting, service
    from .refusal import Refusal

    app = create_app()
    password = click.prompt("New password", hide_input=True, confirmation_prompt=True)
    try:
        with app.app_context(), session_scope(app) as session:
            member = service.find(session, name)
            if member is None:
                raise click.ClickException(f"There is no member called “{name}”.")
            service.reset_password(session, Acting.command_line(), member.id, password)
    except Refusal as refusal:
        raise click.ClickException(refusal.detail) from refusal
    click.echo(f"{member.name}'s password is reset and they are signed out everywhere.")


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
