"""CLI entrypoint for libraryassembler."""
from __future__ import annotations

import os

import click

from . import AppConfig, create_app
from .config import ConfigError


def _show_version(ctx: click.Context, param: click.Parameter, value: bool) -> None:
    if value and not ctx.resilient_parsing:
        from . import version

        click.echo(version.current().text)
        ctx.exit()


def _config() -> AppConfig:
    """The configuration from config.toml, or the plain message of what is wrong with it (ADR 0006)."""
    try:
        return AppConfig.load()
    except ConfigError as error:
        raise click.ClickException(str(error)) from error


def _set_home(ctx: click.Context, param: click.Parameter, value: str | None) -> None:
    if value and not ctx.resilient_parsing:
        os.environ["LIBRARYASSEMBLER_HOME"] = value


@click.group()
@click.option("--home", metavar="DIR", is_eager=True, expose_value=False, callback=_set_home,
              help="The data directory, if not LIBRARYASSEMBLER_HOME or the per-user default. It locates "
                   "config.toml and nothing else; nothing overrides what config.toml says.")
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

    app = create_app(_config())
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

    app = create_app(_config())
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


@cli.group("truth-discovery")
def truth_discovery_group():
    """Truth discovery: how far each metadata source is trusted, and the values chosen from them (ADR 0008)."""


@truth_discovery_group.command("run")
def truth_discovery_run_command():
    """Recompute every source's trust across the library and choose every media's fields again, now.

    The worker does this by itself once a day after 03:00; this is for after a lot of lookups, or to see what it does.
    """
    from .api import truth as truth_api
    from .database import session_scope
    from .members import Acting

    app = create_app(_config())
    with app.app_context(), session_scope(app) as session:
        done = truth_api.run_now(session, Acting.command_line())
    click.echo(f"Scored {done.scores} source fields and looked at {done.media} media: {done.changed} changed, "
               f"{done.waiting} waiting, {done.disputed} disputed.")


@cli.command("backup")
@click.argument("destination", type=click.Path(file_okay=False))
def backup_command(destination: str):
    """Back up the library into a new folder inside DESTINATION, while it runs.

    Copies a consistent snapshot of the SQLite database (on PostgreSQL it tells you to use pg_dump), config.toml and
    the session key, all owner-only. A backup holds every secret in plain text: keep it as carefully as the data
    directory. To restore, see docs/restore.md.
    """
    from pathlib import Path

    from .backup import BackupError, make_backup

    config = _config()
    try:
        result = make_backup(config, Path(destination))
    except BackupError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Backup made in {result.folder}")
    for name, size in result.files:
        click.echo(f"  {name}  {size:,} bytes")
    if result.database_note:
        click.echo(f"\n{result.database_note}")
    click.echo("\nIt holds every secret in plain text. Keep it as carefully as the data directory. "
               "To restore, see docs/restore.md.")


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
        serve(_config(), workers=requested_workers(workers))
    except SingleWorkerRequired as error:
        raise click.UsageError(str(error)) from error


if __name__ == "__main__":
    cli()
