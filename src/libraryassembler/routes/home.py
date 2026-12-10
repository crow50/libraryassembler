"""Homepage routes for LibraryAssembler."""
from __future__ import annotations

from flask import Blueprint, current_app, render_template

bp = Blueprint("home", __name__)


@bp.get("/")
def index():
    """Render a basic HTML landing page."""
    app_config = current_app.config.get("APP_CONFIG")
    app_name = getattr(app_config, "app_name", current_app.config.get("APP_NAME", "LibraryAssembler"))
    return render_template("index.html", app_name=app_name)
