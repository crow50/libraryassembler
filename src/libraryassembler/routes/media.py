"""Media REST API routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import select

from ..database import get_session
from ..models.media_item import MediaItem

bp = Blueprint("media", __name__, url_prefix="/api/media")


@bp.get("")
def list_media():
    """List all media items with optional type filtering."""
    media_type = request.args.get("type")
    stmt = select(MediaItem)
    if media_type:
        stmt = stmt.where(MediaItem.media_type == media_type)

    with get_session() as session:
        items = session.execute(stmt).scalars().all()
        return jsonify([
            {
                "id": item.id,
                "title": item.title,
                "author": item.author,
                "media_type": item.media_type,
                "source": item.source,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat(),
            }
            for item in items
        ])


@bp.get("/<int:item_id>")
def get_media(item_id: int):
    """Get a single media item by ID."""
    with get_session() as session:
        item = session.get(MediaItem, item_id)
        if not item:
            return jsonify({"error": "Media item not found"}), 404
        return jsonify({
            "id": item.id,
            "title": item.title,
            "author": item.author,
            "media_type": item.media_type,
            "source": item.source,
            "created_at": item.created_at.isoformat(),
            "updated_at": item.updated_at.isoformat(),
        })


@bp.post("")
def create_media():
    """Create a new media item."""
    data = request.get_json()
    if not data or "title" not in data:
        return jsonify({"error": "Title is required"}), 400

    item = MediaItem(
        title=data["title"],
        author=data.get("author"),
        media_type=data.get("media_type"),
        source=data.get("source"),
    )

    with get_session() as session:
        session.add(item)
        session.commit()
        session.refresh(item)
        return jsonify({
            "id": item.id,
            "title": item.title,
            "author": item.author,
            "media_type": item.media_type,
            "source": item.source,
        }), 201


@bp.put("/<int:item_id>")
def update_media(item_id: int):
    """Update an existing media item."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400

    with get_session() as session:
        item = session.get(MediaItem, item_id)
        if not item:
            return jsonify({"error": "Media item not found"}), 404

        if "title" in data:
            item.title = data["title"]
        if "author" in data:
            item.author = data["author"]
        if "media_type" in data:
            item.media_type = data["media_type"]
        if "source" in data:
            item.source = data["source"]

        session.commit()
        return jsonify({
            "id": item.id,
            "title": item.title,
            "author": item.author,
            "media_type": item.media_type,
            "source": item.source,
        })


@bp.delete("/<int:item_id>")
def delete_media(item_id: int):
    """Delete a media item."""
    with get_session() as session:
        item = session.get(MediaItem, item_id)
        if not item:
            return jsonify({"error": "Media item not found"}), 404
        session.delete(item)
        session.commit()
        return "", 204
