"""CLI entrypoint for libraryassembler."""
from __future__ import annotations

import click
from . import create_app


@click.group()
def cli():
    """LibraryAssembler CLI."""
    pass


@cli.command("seed")
def seed():
    """Seed the database."""
    app = create_app()
    with app.app_context():
        # This calls the command logic or replicates it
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
                click.echo("Seeded media items.")
            if book_count == 0:
                session.add_all([
                    Book(title="Dune", author="Frank Herbert", file_path="/library/books/dune.epub"),
                    Book(title="Neuromancer", author="William Gibson", file_path="/library/books/neuromancer.epub"),
                    Book(title="Foundation", author="Isaac Asimov", file_path="/library/books/foundation.epub"),
                ])
                click.echo("Seeded books.")
            session.commit()
    click.echo("Database seeded.")


if __name__ == "__main__":
    cli()
