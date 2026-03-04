from __future__ import annotations

from sqlalchemy import select
from libraryassembler.database import session_scope
from libraryassembler.models import Book


def test_healthcheck_endpoint(client):
    """Ensure the healthcheck endpoint is working correctly."""
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "ok"
    assert payload["media_items"] == 0
    assert payload["ingestion_jobs"] == 0


def test_homepage_returns_welcome_message(client):
    """Ensure the homepage returns the welcome message."""
    response = client.get("/")
    assert response.status_code == 200
    # The route returns HTML, not JSON.
    html = response.get_data(as_text=True)
    assert "LibraryAssembler" in html
    assert "Local service is running." in html


def test_init_db_cli(runner):
    """Ensure the init-db CLI command works."""
    result = runner.invoke(args=["init-db"])
    assert result.exit_code == 0
    assert "Database initialised." in result.output


def test_book_model_can_insert_and_query(app):
    """Ensure the book model can be inserted and queried."""
    with app.app_context():
        with session_scope() as session:
            session.add(Book(title="Example", author="Author", file_path="/books/example.epub"))

        with session_scope() as session:
            retrieved = session.execute(select(Book).where(Book.title == "Example")).scalar_one()
            assert retrieved.author == "Author"
            assert retrieved.file_path == "/books/example.epub"
