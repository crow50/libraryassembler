"""Book REST API routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import select

from ..database import get_session
from ..models.book import Book
from services.metadata import MetadataService

bp = Blueprint("books", __name__, url_prefix="/api/books")
metadata_service = MetadataService()


@bp.get("")
def list_books():
    """List all books."""
    stmt = select(Book)
    with get_session() as session:
        books = session.execute(stmt).scalars().all()
        return jsonify([
            {
                "id": book.id,
                "title": book.title,
                "author": book.author,
                "file_path": book.file_path,
                "isbn": book.isbn,
                "cover_url": book.cover_url,
            }
            for book in books
        ])


@bp.get("/<int:book_id>")
def get_book(book_id: int):
    """Get a single book by ID."""
    with get_session() as session:
        book = session.get(Book, book_id)
        if not book:
            return jsonify({"error": "Book not found"}), 404
        return jsonify({
            "id": book.id,
            "title": book.title,
            "author": book.author,
            "file_path": book.file_path,
            "isbn": book.isbn,
            "publisher": book.publisher,
            "published_date": book.published_date,
            "description": book.description,
            "cover_url": book.cover_url,
        })


@bp.post("")
def create_book():
    """Create a new book."""
    data = request.get_json()
    if not data or not all(k in data for k in ("title", "author", "file_path")):
        return jsonify({"error": "Title, author, and file_path are required"}), 400

    book = Book(
        title=data["title"],
        author=data["author"],
        file_path=data["file_path"],
        isbn=data.get("isbn")
    )

    with get_session() as session:
        session.add(book)
        session.commit()
        book_id = book.id

    # Auto-enrichment if ISBN is provided (outside initial session)
    if data.get("isbn"):
        enrich_book_metadata(book_id)

    with get_session() as session:
        book = session.get(Book, book_id)
        return jsonify({
            "id": book.id,
            "title": book.title,
            "author": book.author,
            "file_path": book.file_path,
            "isbn": book.isbn,
        }), 201


@bp.delete("/<int:book_id>")
def delete_book(book_id: int):
    """Delete a book."""
    with get_session() as session:
        book = session.get(Book, book_id)
        if not book:
            return jsonify({"error": "Book not found"}), 404
        session.delete(book)
        session.commit()
        return "", 204


@bp.post("/<int:book_id>/fetch-metadata")
def fetch_metadata_route(book_id: int):
    """Trigger metadata fetch for a specific book."""
    data = request.get_json(silent=True) or {}
    isbn = data.get("isbn")

    with get_session() as session:
        book = session.get(Book, book_id)
        if not book:
            return jsonify({"error": "Book not found"}), 404

        target_isbn = isbn or book.isbn
        if not target_isbn:
            return jsonify({"error": "ISBN required for metadata fetch"}), 400

        metadata = metadata_service.fetch_by_isbn(target_isbn)
        if not metadata:
            return jsonify({"error": "No metadata found"}), 404

        # Update book with metadata
        book.isbn = target_isbn
        book.title = metadata.get("title") or book.title
        book.author = metadata.get("author") if metadata.get("author") is not None else book.author
        book.publisher = metadata.get("publisher") or book.publisher
        book.published_date = metadata.get("published_date") or book.published_date
        book.description = metadata.get("description") or book.description
        book.cover_url = metadata.get("cover_url") or book.cover_url

        session.commit()

        return jsonify({
            "message": "Metadata updated successfully",
            "source": metadata.get("source"),
            "book": {
                "id": book.id,
                "title": book.title,
                "author": book.author,
                "isbn": book.isbn
            }
        })


def enrich_book_metadata(book_id: int):
    """Helper to enrich book metadata."""
    with get_session() as session:
        book = session.get(Book, book_id)
        if not book or not book.isbn:
            return

        metadata = metadata_service.fetch_by_isbn(book.isbn)
        if metadata:
            book.title = metadata.get("title") or book.title
            book.author = metadata.get("author") if metadata.get("author") is not None else book.author
            book.publisher = metadata.get("publisher") or book.publisher
            book.published_date = metadata.get("published_date") or book.published_date
            book.description = metadata.get("description") or book.description
            book.cover_url = metadata.get("cover_url") or book.cover_url
            session.commit()
