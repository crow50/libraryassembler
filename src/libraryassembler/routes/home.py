"""Homepage routes for LibraryAssembler."""
from __future__ import annotations

from flask import Blueprint, current_app, render_template
from sqlalchemy import func, select

from ..database import get_session
from ..models import IngestionJob
from ..models.book import Book
from ..models.media_item import MediaItem

bp = Blueprint("home", __name__)


@bp.get("/")
def index():
    """Render a basic HTML landing page."""
    app_config = current_app.config.get("APP_CONFIG")
    app_name = getattr(app_config, "app_name", current_app.config.get("APP_NAME", "LibraryAssembler"))

    with get_session() as session:
        media_items = session.scalar(select(func.count()).select_from(MediaItem)) or 0
        books = session.scalar(select(func.count()).select_from(Book)) or 0
        ingestion_jobs = session.scalar(select(func.count()).select_from(IngestionJob)) or 0

    return render_template(
        "index.html",
        app_name=app_name,
        media_items=int(media_items),
        books=int(books),
        ingestion_jobs=int(ingestion_jobs),
    )
