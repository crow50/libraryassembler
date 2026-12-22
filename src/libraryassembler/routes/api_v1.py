"""The /api/v1 routes. Each parses the request, calls a service and renders; none holds logic."""
from __future__ import annotations

from flask import Blueprint, current_app
from spectree import Response

from .. import health, version
from ..api import me
from ..api.schemas import HealthResponse, MeResponse, ProblemDetails
from ..api.spec import PREFIX, spec
from ..database import get_session
from ..members import web
from ..members.sessions import public

bp = Blueprint("api_v1", __name__, url_prefix=PREFIX)


@bp.get("/health")
@public
@spec.validate(resp=Response(HTTP_200=HealthResponse, HTTP_500=ProblemDetails), tags=["system"],
               force_resp_serialize=True, operation_id="getHealth")
def get_health():
    """Say whether the library and its database answer."""
    return HealthResponse(status=health.check(get_session()).status, version=version.current().text)


@bp.get("/me")
@spec.validate(resp=Response(HTTP_200=MeResponse, HTTP_401=ProblemDetails, HTTP_429=ProblemDetails), tags=["system"],
               force_resp_serialize=True, operation_id="getMe")
def get_me():
    """Say who the call is made as: the member, with the role they have now, and the key it came through."""
    return me.describe(web.current_key())


@bp.get("/openapi.json")
@public
def openapi_document():
    """The OpenAPI document of this API. It is not in the document itself."""
    return current_app.json.response(spec.spec)


__all__ = ["bp"]
