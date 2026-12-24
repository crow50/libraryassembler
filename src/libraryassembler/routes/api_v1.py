"""The /api/v1 routes. Each parses the request, calls a service and renders; none holds logic."""
from __future__ import annotations

from flask import Blueprint, current_app
from spectree import Response

from .. import health, version
from ..api import me
from ..api import media as media_api
from ..api.schemas import (HealthResponse, MediaIn, MediaListQuery, MediaOut, MediaPage, MeResponse,
                           ProblemDetails)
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


@bp.get("/media")
@spec.validate(query=MediaListQuery, resp=Response(HTTP_200=MediaPage, HTTP_400=ProblemDetails,
                                                   HTTP_401=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="listMedia")
def list_media(query: MediaListQuery):
    """List the library's media, in the order they were made, one page at a time. Filter by kind."""
    return media_api.listing(get_session(), query)


@bp.get("/media/<int:media_id>")
@spec.validate(resp=Response(HTTP_200=MediaOut, HTTP_401=ProblemDetails, HTTP_404=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="getMedia")
def get_media(media_id: int):
    """One media with its identifiers and copies."""
    return media_api.one(get_session(), media_id)


@bp.post("/media")
@spec.validate(json=MediaIn, resp=Response(HTTP_201=MediaOut, HTTP_400=ProblemDetails, HTTP_401=ProblemDetails,
                                           HTTP_403=ProblemDetails, HTTP_409=ProblemDetails), tags=["media"],
               force_resp_serialize=True, operation_id="createMedia")
def create_media(json: MediaIn):
    """Add a media by hand. Needs a read-write key. An identifier another media already has is refused (409)."""
    return media_api.create(get_session(), web.acting(), json), 201


@bp.get("/openapi.json")
@public
def openapi_document():
    """The OpenAPI document of this API. It is not in the document itself."""
    return current_app.json.response(spec.spec)


__all__ = ["bp"]
