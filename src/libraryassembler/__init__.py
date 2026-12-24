"""LibraryAssembler Flask application factory."""
from __future__ import annotations

import click
from flask import Flask

from . import api, library, members
from .api import limits
from .config import AppConfig
from .database import init_app as init_database, init_db
from .members import web as members_web
from .routes import register_blueprints
from .routes.api_v1 import bp as api_v1_bp
from .ui import init_app as init_ui


def create_app(config: AppConfig | None = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)

    config = config or AppConfig.load()
    config.apply(app)
    app.config["APP_CONFIG"] = config

    init_database(app)
    init_ui(app)
    from . import version  # imported here so `python -m libraryassembler.version` runs without a warning

    version.init_app(app)
    members.init_app(app)
    api.init_app(app)
    register_blueprints(app)
    members_web.init_app(app)
    library.prerequisites.init_app(app)  # after the hook that knows who is asking
    limits.init_app(app, api_v1_bp)

    @app.cli.command("init-db")
    def init_db_command() -> None:
        """Initialise the SQL database tables."""
        init_db()
        click.echo("Database initialised.")

    return app


__all__ = ["create_app", "AppConfig", "library"]
