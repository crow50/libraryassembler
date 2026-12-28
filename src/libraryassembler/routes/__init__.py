"""Route registration helpers."""
from __future__ import annotations

from flask import Flask

from .account import bp as account_bp
from .api_v1 import bp as api_v1_bp
from .auth import bp as auth_bp
from .bulk import bp as bulk_bp
from .checklist import bp as checklist_bp
from .downloading import bp as downloading_bp
from .follows import bp as follows_bp
from .getting import bp as getting_bp
from .history import bp as history_bp
from .home import bp as home_bp
from .ingest import bp as ingest_bp
from .library import bp as library_bp
from .members import bp as members_bp
from .notifications import bp as notifications_bp
from .opds import bp as opds_bp
from .recycle import bp as recycle_bp
from .review import bp as review_bp
from .settings import bp as settings_bp
from .setup import bp as setup_bp
from .wantlists import bp as wantlists_bp


def register_blueprints(app: Flask) -> None:
    """Attach all application blueprints to the Flask instance."""
    app.register_blueprint(account_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(bulk_bp)
    app.register_blueprint(checklist_bp)
    app.register_blueprint(downloading_bp)
    app.register_blueprint(follows_bp)
    app.register_blueprint(getting_bp)
    app.register_blueprint(history_bp)
    app.register_blueprint(home_bp)
    app.register_blueprint(ingest_bp)
    app.register_blueprint(library_bp)
    app.register_blueprint(members_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(opds_bp)
    app.register_blueprint(recycle_bp)
    app.register_blueprint(review_bp)
    app.register_blueprint(setup_bp)
    app.register_blueprint(wantlists_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(api_v1_bp)


__all__ = ["register_blueprints"]
