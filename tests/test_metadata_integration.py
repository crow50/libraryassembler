from __future__ import annotations
from unittest.mock import Mock, patch
from libraryassembler.models.book import Book
from libraryassembler.database import get_session

def test_auto_enrichment_on_create(client, monkeypatch):
    """Test that creating a book with ISBN triggers auto-enrichment."""
    isbn = "9780140328721"
    
    # Mock metadata service response
    mock_metadata = {
        "isbn": isbn,
        "title": "Matilda (Enriched)",
        "author": "Roald Dahl",
        "publisher": "Puffin",
        "published_date": "1988",
        "description": "Enriched description",
        "cover_url": "http://example.com/cover.jpg",
        "source": "Mock"
    }
    
    with patch("libraryassembler.routes.books.metadata_service.fetch_by_isbn", return_value=mock_metadata):
        response = client.post("/api/books", json={
            "title": "Matilda",
            "author": "R. Dahl",
            "file_path": "/books/matilda.epub",
            "isbn": isbn
        })
        
        assert response.status_code == 201
        data = response.get_json()
        book_id = data["id"]
        
        # Verify the book was enriched in the DB
        with get_session() as session:
            book = session.get(Book, book_id)
            assert book.title == "Matilda (Enriched)"
            assert book.publisher == "Puffin"
            assert book.cover_url == "http://example.com/cover.jpg"

def test_manual_metadata_fetch_trigger(client, monkeypatch):
    """Test the POST /api/books/{id}/fetch-metadata endpoint."""
    # 1. Create a book without metadata
    with get_session() as session:
        book = Book(title="Old Title", author="Old Author", file_path="/path", isbn="1234567890")
        session.add(book)
        session.commit()
        book_id = book.id

    mock_metadata = {
        "isbn": "1234567890",
        "title": "New Title",
        "author": "New Author",
        "source": "Mock"
    }

    with patch("libraryassembler.routes.books.metadata_service.fetch_by_isbn", return_value=mock_metadata):
        response = client.post(f"/api/books/{book_id}/fetch-metadata")
        assert response.status_code == 200
        
        # Check DB update
        with get_session() as session:
            book = session.get(Book, book_id)
            assert book.title == "New Title"
            assert book.author == "New Author"
