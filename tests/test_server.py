"""One process, one port: uvicorn, a Starlette front, and Flask mounted behind it (docs/api.md, ADR 0004).

The Starlette test client drives the composed application the way uvicorn would, so these tests cover the real
front, not Flask on its own.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request

import pytest
import uvicorn
from flask import Flask
from libraryassembler import AppConfig
from libraryassembler import asgi, server
from libraryassembler.cli import cli
from click.testing import CliRunner
from starlette.testclient import TestClient


def _migrate(config: AppConfig) -> None:
    """What ``libraryassembler init-db`` does before a server is started: the pages read the member table."""
    from libraryassembler import create_app
    from libraryassembler.database import get_engine, init_db

    app = create_app(config)
    with app.app_context():
        init_db()
    get_engine(app).dispose()


@pytest.fixture
def config_for(tmp_path):
    def _config(base_url: str = "") -> AppConfig:
        return AppConfig(
            database_url=f"sqlite:///{tmp_path / 'front.db'}",
            testing=True,
            secret_key="test-secret",
            base_url=base_url,
        )

    return _config


@pytest.fixture
def front(config_for):
    """The composed application for a base URL, as a test client."""

    def _front(base_url: str = "") -> TestClient:
        config = config_for(base_url)
        _migrate(config)
        return TestClient(asgi.create_asgi_app(config))

    return _front


# --- a page from Flask through the Starlette front --------------------------------------------------------------


def test_a_page_from_flask_comes_through_the_starlette_front(front):
    response = front().get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "LibraryAssembler" in response.text
    assert "First start" in response.text  # nobody is signed in and there is no admin, so: the setup page


def test_flask_json_routes_come_through_too(front):
    response = front().get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_flask_answers_not_found_for_what_it_does_not_have(front):
    assert front().get("/no/such/page").status_code == 404


# --- under a sub-path -------------------------------------------------------------------------------------------


def test_under_a_sub_path_a_page_comes_through_and_links_carry_the_prefix(front):
    client = front("https://home.example/library")

    response = client.get("/library/")

    assert response.status_code == 200
    assert "First start" in response.text
    assert 'action="/library/setup"' in response.text


def test_under_a_sub_path_flask_routes_answer_below_it(front):
    response = front("https://home.example/library").get("/library/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_under_a_sub_path_nothing_answers_outside_it(front):
    client = front("https://home.example/library")

    assert client.get("/").status_code == 404
    assert client.get("/api/v1/health").status_code == 404


def test_the_sub_path_without_its_trailing_slash_leads_to_the_page(front):
    response = front("/library").get("/library", follow_redirects=True)

    assert response.status_code == 200
    assert "First start" in response.text


def test_a_deeper_sub_path_works_the_same(front):
    client = front("http://nas.local:8080/apps/books/")

    assert client.get("/apps/books/api/v1/health").json()["status"] == "ok"
    assert 'action="/apps/books/setup"' in client.get("/apps/books/").text


def test_flask_is_told_the_base_url(config_for):
    from libraryassembler import create_app

    assert create_app(config_for("https://home.example/library")).config["BASE_URL"] == "https://home.example/library"


@pytest.mark.parametrize(
    "base_url, expected",
    [
        ("", ""),
        ("   ", ""),
        ("/", ""),
        ("http://localhost:8000", ""),
        ("https://home.example/", ""),
        ("/library", "/library"),
        ("/library/", "/library"),
        ("https://home.example/library", "/library"),
        ("https://home.example:8443/library/", "/library"),
        ("http://nas.local/apps/books", "/apps/books"),
        ("/a_b/c.d/e~f-g", "/a_b/c.d/e~f-g"),
    ],
)
def test_the_sub_path_is_read_from_the_base_url(base_url, expected):
    assert asgi.base_path(base_url) == expected


@pytest.mark.parametrize(
    "base_url",
    [
        "library",
        "ftp://home.example/library",
        "https://",
        "//home.example/library",
        "https://home.example/library?x=1",
        "https://home.example/library#top",
        "/library?x=1",
        "/library/../etc",
        "/library/./x",
        "/has space",
        "/percent%20encoded",
    ],
)
def test_a_base_url_that_cannot_be_a_prefix_is_refused_with_the_reason(base_url):
    with pytest.raises(ValueError, match="base_url"):
        asgi.base_path(base_url)


def test_the_app_will_not_start_on_a_bad_base_url(config_for):
    with pytest.raises(ValueError, match="base_url"):
        asgi.create_asgi_app(config_for("not a url"))


# --- /mcp is reserved -------------------------------------------------------------------------------------------


@pytest.fixture
def flask_claiming_mcp():
    app = Flask("claims-mcp")

    @app.route("/mcp", methods=["GET", "POST"])
    @app.route("/mcp/<path:rest>", methods=["GET", "POST"])
    def flask_mcp(rest: str = ""):
        return "flask answered", 200

    @app.get("/")
    def home():
        return "flask home"

    return app


def test_mcp_is_reserved_so_flask_never_answers_it(flask_claiming_mcp):
    client = TestClient(asgi.compose(flask_claiming_mcp))

    for response in (client.get("/mcp"), client.post("/mcp"), client.get("/mcp/anything/below")):
        assert response.status_code == 501
        assert response.headers["content-type"].startswith("application/problem+json")
        assert "MCP" in response.json()["detail"]
    assert client.get("/").text == "flask home"


def test_mcp_is_reserved_below_the_sub_path_only(flask_claiming_mcp):
    client = TestClient(asgi.compose(flask_claiming_mcp, base_path="/library"))

    assert client.get("/library/mcp").status_code == 501
    assert client.get("/mcp").status_code == 404
    assert client.get("/library/").text == "flask home"


# --- one worker only --------------------------------------------------------------------------------------------


def test_one_worker_is_accepted():
    server.ensure_single_worker(1)


@pytest.mark.parametrize("workers", [2, 4, 0, -1])
def test_any_other_worker_count_is_refused_with_the_reason(workers):
    with pytest.raises(server.SingleWorkerRequired) as refused:
        server.ensure_single_worker(workers)

    message = str(refused.value)
    assert str(workers) in message
    assert "one worker" in message
    assert "twice" in message
    assert "ADR 0004" in message


@pytest.mark.parametrize(
    "option, environ, expected",
    [
        (None, {}, 1),
        (1, {}, 1),
        (3, {}, 3),
        (None, {"WEB_CONCURRENCY": "4"}, 4),
        (1, {"WEB_CONCURRENCY": "4"}, 4),
        (None, {"WEB_CONCURRENCY": "1"}, 1),
        (None, {"WEB_CONCURRENCY": "lots"}, 1),
    ],
)
def test_the_worker_count_asked_for_is_the_largest_of_the_flag_and_the_environment(option, environ, expected):
    assert server.requested_workers(option, environ) == expected


@pytest.fixture
def uvicorn_calls(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))
    monkeypatch.setenv("LIBRARYASSEMBLER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    return calls


def test_serve_starts_uvicorn_once_with_one_worker_on_the_configured_address(uvicorn_calls, config_for):
    config = config_for("/library")
    config.host = "0.0.0.0"
    config.port = 8123

    server.serve(config)

    [(app, kwargs)] = uvicorn_calls
    assert kwargs["host"] == "0.0.0.0"
    assert kwargs["port"] == 8123
    assert kwargs["workers"] == 1
    assert kwargs["proxy_headers"] is False
    assert TestClient(app).get("/library/api/v1/health").status_code == 200


def test_serve_with_more_than_one_worker_never_starts_uvicorn(uvicorn_calls):
    with pytest.raises(server.SingleWorkerRequired):
        server.serve(workers=2)

    assert uvicorn_calls == []


def test_the_serve_command_starts_the_server(uvicorn_calls):
    result = CliRunner().invoke(cli, ["serve"])

    assert result.exit_code == 0, result.output
    assert len(uvicorn_calls) == 1


def test_the_serve_command_refuses_more_than_one_worker_with_a_clear_message(uvicorn_calls):
    result = CliRunner().invoke(cli, ["serve", "--workers", "3"])

    assert result.exit_code != 0
    assert "one worker process" in result.output
    assert "3 were asked for" in result.output
    assert "ADR 0004" in result.output
    assert uvicorn_calls == []


def test_the_serve_command_refuses_a_worker_count_set_in_the_environment(uvicorn_calls):
    result = CliRunner().invoke(cli, ["serve"], env={"WEB_CONCURRENCY": "2"})

    assert result.exit_code != 0
    assert "2 were asked for" in result.output
    assert uvicorn_calls == []


def test_the_serve_command_lists_workers_as_always_one():
    result = CliRunner().invoke(cli, ["serve", "--help"])

    assert "--workers" in result.output
    assert "Always 1" in result.output


# --- the real thing: a socket, uvicorn, one port ----------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def running(config_for):
    """Run the composed app under a real uvicorn server on a free port, and stop it afterwards."""
    started = []

    def _run(base_url: str = "", announce_setup: bool = False) -> str:
        port = _free_port()
        config = config_for(base_url)
        _migrate(config)
        application = asgi.create_asgi_app(config, announce_setup=announce_setup)
        instance = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port, log_level="warning",
                                                 proxy_headers=False))
        thread = threading.Thread(target=instance.run, daemon=True)
        thread.start()
        started.append((instance, thread))
        deadline = time.monotonic() + 10
        while not instance.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.02)
        return f"http://127.0.0.1:{port}"

    yield _run
    for instance, thread in started:
        instance.should_exit = True
        thread.join(timeout=10)


def test_over_a_real_socket_one_port_serves_pages_the_api_and_the_mcp_path_that_asks_for_a_key(running):
    base = running()

    with urllib.request.urlopen(f"{base}/") as page:
        assert page.status == 200
        assert "First start" in page.read().decode()
    with urllib.request.urlopen(f"{base}/api/v1/health") as health:
        assert json.loads(health.read())["status"] == "ok"
    with pytest.raises(urllib.error.HTTPError) as mcp:
        urllib.request.urlopen(f"{base}/mcp")
    assert mcp.value.code == 401  # the MCP server is there, and asks for the API's key like the API
    assert json.loads(mcp.value.read())["reason"] == "api_key_missing"


def test_over_a_real_socket_the_sub_path_applies(running):
    base = running("https://home.example/library")

    with urllib.request.urlopen(f"{base}/library/") as page:
        assert page.status == 200
        assert 'action="/library/setup"' in page.read().decode()
    with pytest.raises(urllib.error.HTTPError) as outside:
        urllib.request.urlopen(f"{base}/")
    assert outside.value.code == 404


def test_over_a_real_socket_slice_1_works_from_setup_to_a_refused_revoked_key(running, capsys):
    """Setup, an API key made on the account page, a program using it, and the refusal once it is revoked: through
    the real front, with nothing faked between the socket and the database."""
    import http.cookiejar
    import re
    import urllib.parse

    base = running(announce_setup=True)
    code = re.search(r"Setup code: (\S+)", capsys.readouterr().out).group(1)
    browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def page(path: str) -> str:
        return browser.open(f"{base}{path}").read().decode()

    def post(path: str, form: str, **data) -> str:
        token = re.search(r'name="csrf_token" value="([^"]+)"', page(form)).group(1)
        body = urllib.parse.urlencode({"csrf_token": token, **data}).encode()
        return browser.open(urllib.request.Request(f"{base}{path}", data=body)).read().decode()

    def api(path: str, key: str | None):
        request = urllib.request.Request(f"{base}{path}", headers={"Authorization": f"Bearer {key}"} if key else {})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    assert "First start" in page("/")
    home = post("/setup", "/setup", code=code, name="Ana", password="correct horse battery staple")
    assert "Welcome, Ana" in home
    shown = post("/account/keys", "/account", label="agent-laptop", scope="read_only", expiry="never")
    key = re.search(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}", shown).group(0)  # the page the redirect led to
    assert key not in page("/account")  # and it is not shown again

    assert api("/api/v1/me", None)[0] == 401
    status, body = api("/api/v1/me", key)
    assert (status, body["member"], body["key"]["label"]) == (200, {"name": "Ana", "role": "admin"}, "agent-laptop")

    revoke = re.search(r"/account/keys/(\d+)/revoke", page("/account")).group(0)
    post(revoke, "/account")
    status, body = api("/api/v1/me", key)
    assert (status, body["reason"]) == (401, "api_key_revoked")
