"""LibraryAssembler Flask application factory."""
from __future__ import annotations

import click
from flask import Flask

from .config import AppConfig
from .database import init_app as init_database, init_db
from .routes import register_blueprints


def create_app(config: AppConfig | None = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)

    config = config or AppConfig.from_env()
    config.apply(app)
    app.config["APP_CONFIG"] = config

    init_database(app)
    register_blueprints(app)

    @app.cli.command("init-db")
    def init_db_command() -> None:
        """Initialise the SQL database tables."""
        init_db()
        click.echo("Database initialised.")

    @app.cli.command("seed-db")
    def seed_db_command() -> None:
        """Seed the database with sample rows for development."""
        from .database import get_session
        from .models.book import Book
        from .models.media_item import MediaItem

        with get_session() as session:
            # Only seed if empty
            media_count = session.query(MediaItem).count()
            book_count = session.query(Book).count()
            if media_count == 0:
                session.add_all([
                    MediaItem(title="Dune", author="Frank Herbert", media_type="book", source="seed"),
                    MediaItem(title="Neuromancer", author="William Gibson", media_type="book", source="seed"),
                    MediaItem(title="Foundation", author="Isaac Asimov", media_type="book", source="seed"),
                    MediaItem(title="The Pragmatic Programmer", author="Hunt/Thomas", media_type="book", source="seed"),
                    MediaItem(title="Linux Basics", author="Various", media_type="magazine", source="seed"),
                ])
            if book_count == 0:
                session.add_all([
                    Book(title="Dune", author="Frank Herbert", file_path="/library/books/dune.epub"),
                    Book(title="Neuromancer", author="William Gibson", file_path="/library/books/neuromancer.epub"),
                    Book(title="Foundation", author="Isaac Asimov", file_path="/library/books/foundation.epub"),
                ])
            session.commit()
        click.echo("Database seeded.")

    return app


__all__ = ["create_app", "AppConfig"]
