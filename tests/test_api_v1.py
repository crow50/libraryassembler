"""The /api/v1 skeleton: health, the OpenAPI document that keeps in step with the routes, and problem details.

ADR 0009 and docs/api.md. The first group is the ticket's two "done when" lines; the rest pin the conventions every
later endpoint inherits.
"""
from __future__ import annotations

import json

import pytest
from libraryassembler import reasons
from libraryassembler.api.problems import ApiRefusal, InvalidRequest
from libraryassembler.api.schemas import PageParams
from libraryassembler.api.spec import PREFIX, spec
from openapi_spec_validator import validate
from pydantic import BaseModel
from spectree import Response

PROBLEM = "application/problem+json"


class Echo(BaseModel):
    """A stand-in response model for the throwaway routes these tests add."""

    status: str


SKIPPED_METHODS = {"HEAD", "OPTIONS"}


def openapi_of(client) -> dict:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    return response.get_json()


def undocumented_routes(app, document: dict) -> list[str]:
    """Every /api/v1 route (but the document itself) that the OpenAPI document does not list, as "GET /path"."""
    missing = []
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(PREFIX + "/") or rule.rule == f"{PREFIX}/openapi.json":
            continue
        documented = document["paths"].get(_openapi_path(rule.rule), {})
        for method in sorted(rule.methods - SKIPPED_METHODS):
            if method.lower() not in documented:
                missing.append(f"{method} {rule.rule}")
    return missing


def _openapi_path(rule: str) -> str:
    import re

    return re.sub(r"<(?:[^:>]+:)?([^>]+)>", r"{\1}", rule)


# --- health -------------------------------------------------------------------------------------------------------


def test_health_answers_under_the_versioned_path(client):
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert response.get_json()["status"] == "ok"


def test_the_old_unversioned_health_path_is_gone(client):
    assert client.get("/api/health").status_code == 404


def test_health_is_in_the_served_openapi_document(client):
    document = openapi_of(client)

    operation = document["paths"]["/api/v1/health"]["get"]
    assert operation["operationId"] == "getHealth"
    assert "200" in operation["responses"]


# --- the OpenAPI document -----------------------------------------------------------------------------------------


def test_the_served_openapi_document_is_valid(client):
    document = openapi_of(client)

    validate(document)
    assert document["openapi"].startswith("3.")
    assert document["info"]["title"] == "LibraryAssembler API"
    assert document["info"]["version"] == "v1"


def test_the_document_is_in_step_with_the_routes(app, client):
    assert undocumented_routes(app, openapi_of(client)) == []


def test_the_in_step_check_names_a_route_that_is_missing_from_the_document(make_app):
    app = make_app("undocumented")

    @app.get("/api/v1/forgotten")
    def forgotten():
        return "no decorator, so no entry in the document"

    document = app.test_client().get("/api/v1/openapi.json").get_json()

    assert undocumented_routes(app, document) == ["GET /api/v1/forgotten"]


def test_a_route_that_is_decorated_is_in_the_document_with_its_path_parameters(make_app, open_routes):
    app = make_app("decorated")

    @app.get("/api/v1/things/<int:thing_id>")
    @spec.validate(resp=Response(HTTP_200=Echo), operation_id="getThing", force_resp_serialize=True)
    def get_thing(thing_id: int):
        return Echo(status=str(thing_id))

    open_routes(app)
    client = app.test_client()
    document = client.get("/api/v1/openapi.json").get_json()

    assert "/api/v1/things/{thing_id}" in document["paths"]
    assert undocumented_routes(app, document) == []
    assert client.get("/api/v1/things/7").get_json() == {"status": "7"}


def test_the_document_does_not_list_itself(client):
    assert "/api/v1/openapi.json" not in openapi_of(client)["paths"]


def test_the_document_is_rebuilt_for_each_application(make_app):
    first = make_app("first")
    first.test_client().get("/api/v1/openapi.json")
    second = make_app("second")

    @second.get("/api/v1/extra")
    @spec.validate(resp=Response(HTTP_200=Echo), operation_id="getExtra", force_resp_serialize=True)
    def extra():
        return Echo(status="x")

    assert "/api/v1/extra" in second.test_client().get("/api/v1/openapi.json").get_json()["paths"]


@pytest.mark.parametrize(
    "path", ["/api/v1/redoc", "/api/v1/swagger", "/api/v1/scalar", "/apidoc/swagger", "/apidoc/redoc"]
)
def test_no_documentation_page_is_served_because_those_load_from_a_cdn(client, path):
    assert client.get(path).status_code == 404


def test_no_cors_headers_are_sent(client):
    origin = {"Origin": "https://elsewhere.example"}
    for response in (
        client.get("/api/v1/health", headers=origin),
        client.options("/api/v1/health", headers={**origin, "Access-Control-Request-Method": "GET"}),
    ):
        assert not [name for name in response.headers.keys() if name.lower().startswith("access-control-")]


# --- problem details ----------------------------------------------------------------------------------------------


@pytest.fixture
def refusing_app(make_app, open_routes):
    app = make_app("refusals")

    @app.get("/api/v1/_test/scope")
    def scope():
        raise ApiRefusal("api_scope_too_small", {"key_id": "AbCd1234", "scope": "read-only",
                                                 "required": "read-write"})

    @app.get("/api/v1/_test/limited")
    def limited():
        raise ApiRefusal("api_rate_limited", {"limit": 120, "window": 60, "retry_after": 17})

    @app.get("/api/v1/_test/off")
    def off():
        raise ApiRefusal("api_switched_off")

    @app.get("/api/v1/_test/crash")
    def crash():
        raise RuntimeError("secret detail that must not reach the client")

    @app.get("/api/v1/_test/list")
    @spec.validate(query=PageParams, resp=Response(HTTP_200=Echo), force_resp_serialize=True)
    def listing(query: PageParams):
        return Echo(status=str(query.limit))

    @app.get("/api/v1/_test/wrong")
    @spec.validate(resp=Response(HTTP_200=Echo), force_resp_serialize=True)
    def wrong():
        return {"unexpected": True}

    @app.get("/_test/page-not-api")
    def not_api():
        raise ApiRefusal("api_switched_off")

    return open_routes(app)


def test_a_refused_request_returns_problem_details_with_a_reason_code_from_the_list(refusing_app):
    response = refusing_app.test_client().get("/api/v1/_test/scope")

    assert response.status_code == 403
    assert response.mimetype == PROBLEM
    body = response.get_json(force=True)
    assert body["reason"] == "api_scope_too_small"
    assert body["reason"] in reasons.REASONS
    assert body["details"] == {"key_id": "AbCd1234", "scope": "read-only", "required": "read-write"}
    assert body["status"] == 403
    assert body["title"] == "Forbidden"
    assert body["type"] == "urn:libraryassembler:reason:api_scope_too_small"
    assert body["detail"] == reasons.sentence("api_scope_too_small", body["details"])


def test_a_refusal_with_no_details_still_carries_the_empty_details(refusing_app):
    body = refusing_app.test_client().get("/api/v1/_test/off").get_json(force=True)

    assert (body["reason"], body["details"]) == ("api_switched_off", {})


def test_going_over_the_rate_limit_says_when_to_try_again(refusing_app):
    response = refusing_app.test_client().get("/api/v1/_test/limited")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "17"
    assert response.get_json(force=True)["reason"] == "api_rate_limited"


@pytest.mark.parametrize(
    "code, status",
    [("api_key_revoked", 401), ("api_key_expired", 401), ("api_scope_too_small", 403), ("api_switched_off", 503),
     ("api_rate_limited", 429), ("undo_admin_only", 403), ("undo_file_changed", 409), ("undo_place_taken", 409)],
)
def test_each_reason_an_api_call_can_meet_has_its_status(code, status):
    from libraryassembler.api.problems import STATUS_FOR_REASON

    assert STATUS_FOR_REASON[code] == status
    assert code in reasons.REASONS


def test_every_status_mapped_is_for_a_reason_on_the_list():
    from libraryassembler.api.problems import STATUS_FOR_REASON

    assert set(STATUS_FOR_REASON) <= set(reasons.REASONS)


def test_a_refusal_is_checked_where_it_is_written():
    with pytest.raises(reasons.UnknownReason):
        ApiRefusal("made_up")
    with pytest.raises(ValueError, match="does not declare"):
        ApiRefusal("api_switched_off", {"why": "because"})
    with pytest.raises(ValueError, match="needs the detail"):
        ApiRefusal("api_key_revoked", {"key_id": "AbCd1234"})


def test_a_reason_with_no_mapped_status_must_be_given_one():
    with pytest.raises(ValueError, match="no HTTP status"):
        ApiRefusal("grab_stalled", {"timeout": 60})

    assert ApiRefusal("grab_stalled", {"timeout": 60}, status=409).status == 409


def test_an_unknown_api_path_is_problem_details_not_an_html_page(refusing_app):
    response = refusing_app.test_client().get("/api/v1/no/such/thing")

    assert response.status_code == 404
    assert response.mimetype == PROBLEM
    body = response.get_json(force=True)
    assert (body["type"], body["title"], body["status"]) == ("about:blank", "Not Found", 404)
    assert "reason" not in body


def test_a_wrong_method_is_problem_details_that_still_say_what_is_allowed(client):
    response = client.post("/api/v1/health")

    assert response.status_code == 405
    assert response.mimetype == PROBLEM
    assert "GET" in response.headers["Allow"]


def test_paths_outside_the_api_keep_the_ordinary_html_errors(refusing_app):
    response = refusing_app.test_client().get("/no/such/page")

    assert response.status_code == 404
    assert response.mimetype == "text/html"


def test_a_bad_query_is_problem_details_that_name_the_field_and_echo_no_input(refusing_app):
    response = refusing_app.test_client().get("/api/v1/_test/list?limit=500")

    assert response.status_code == 400
    assert response.mimetype == PROBLEM
    body = response.get_json(force=True)
    assert body["errors"][0]["loc"] == ["limit"]
    assert set(body["errors"][0]) == {"loc", "msg", "type"}
    assert "500" not in json.dumps(body["errors"])
    assert "reason" not in body


def test_a_good_query_is_used(refusing_app):
    assert refusing_app.test_client().get("/api/v1/_test/list?limit=7").get_json() == {"status": "7"}


def test_a_crash_is_a_generic_problem_that_does_not_leak_the_cause(refusing_app, caplog):
    response = refusing_app.test_client().get("/api/v1/_test/crash")

    assert response.status_code == 500
    assert response.mimetype == PROBLEM
    assert "secret detail" not in response.get_data(as_text=True)
    assert "secret detail" in caplog.text


def test_a_response_that_does_not_match_its_model_is_a_server_error_not_sent_half_right(refusing_app):
    response = refusing_app.test_client().get("/api/v1/_test/wrong")

    assert response.status_code == 500
    assert response.mimetype == PROBLEM


def test_a_crash_outside_the_api_is_not_swallowed(make_app, open_routes):
    app = make_app("outside")

    @app.get("/boom")
    def boom():
        raise RuntimeError("boom")

    open_routes(app)
    with pytest.raises(RuntimeError, match="boom"):
        app.test_client().get("/boom")


def test_invalid_request_carries_what_it_is_given():
    error = InvalidRequest([{"loc": ["x"], "msg": "bad", "type": "t"}], "Nope.")

    assert error.errors == [{"loc": ["x"], "msg": "bad", "type": "t"}]
    assert str(error) == "Nope."


def test_the_problem_details_work_under_a_sub_path(refusing_app):
    from libraryassembler import asgi
    from starlette.testclient import TestClient

    client = TestClient(asgi.compose(refusing_app, base_path="/library"))

    assert client.get("/library/api/v1/health").json()["status"] == "ok"
    refused = client.get("/library/api/v1/_test/scope")
    assert refused.status_code == 403
    assert refused.headers["content-type"].startswith(PROBLEM)
    assert client.get("/library/api/v1/nothing").headers["content-type"].startswith(PROBLEM)
    assert client.get("/library/nothing").headers["content-type"].startswith("text/html")
