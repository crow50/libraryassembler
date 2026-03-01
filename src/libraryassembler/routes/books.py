"""Book REST API routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import select

from ..database import get_session
from ..models.book import Book

bp = Blueprint("books", __name__, url_prefix="/api/books")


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
    )

    with get_session() as session:
        session.add(book)
        session.commit()
        session.refresh(book)
        return jsonify({
            "id": book.id,
            "title": book.title,
            "author": book.author,
            "file_path": book.file_path,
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
