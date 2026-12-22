"""Members, roles and (from slice 1's later tickets) sign-in: the people of the household (spec 3, 4.1)."""
from __future__ import annotations

from flask import Flask
from werkzeug.exceptions import NotFound

from . import keys, models, roles, service, setup
from .models import Member
from .roles import Area, Role
from .service import Acting, NoSuchMember


def init_app(app: Flask) -> None:
    setup.init_app(app)
    app.extensions[keys.REVEALS_KEY] = keys.Reveals()

    @app.errorhandler(NoSuchMember)
    @app.errorhandler(keys.NoSuchKey)
    def no_such_thing(error: LookupError):
        return app.handle_http_exception(NotFound(str(error)))


__all__ = ["Acting", "Area", "Member", "NoSuchMember", "Role", "init_app", "keys", "models", "roles", "service",
           "setup"]
