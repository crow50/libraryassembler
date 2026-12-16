"""Health check endpoints."""
from __future__ import annotations

from flask import Blueprint, jsonify
from sqlalchemy import text

from ..database import get_session

bp = Blueprint("health", __name__, url_prefix="/api")


@bp.get("/health")
def healthcheck():
    """Return basic application health, confirming the database answers."""
    get_session().execute(text("SELECT 1"))
    return jsonify({"status": "ok"}), 200


__all__ = ["bp"]
