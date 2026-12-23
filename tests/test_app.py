"""Behaviour of the application as a household's service: start-up, health, landing page, CLI."""
from __future__ import annotations

from libraryassembler import AppConfig, create_app
from sqlalchemy import inspect


def test_app_uses_the_configuration_it_is_given(tmp_path):
    config = AppConfig(
        app_name="Our Shelf",
        database_url=f"sqlite:///{tmp_path / 'shelf.db'}",
        secret_key="given-secret",
        testing=True,
    )

    app = create_app(config)

    assert app.config["SECRET_KEY"] == "given-secret"
    assert app.config["APP_NAME"] == "Our Shelf"
    assert app.config["SQLALCHEMY_DATABASE_URI"] == f"sqlite:///{tmp_path / 'shelf.db'}"


def test_healthcheck_reports_ok_as_json(client):
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json()["status"] == "ok"


def test_homepage_is_html_naming_the_application(signed_in_client):
    response = signed_in_client.get("/")

    assert response.status_code == 200
    assert response.mimetype == "text/html"
    html = response.get_data(as_text=True)
    assert "LibraryAssembler" in html
    assert "Local service is running." in html


def test_unknown_routes_are_not_found(client):
    assert client.get("/no/such/page").status_code == 404


def test_init_db_cli_creates_the_database_tables(make_app):
    app = make_app()

    result = app.test_cli_runner().invoke(args=["init-db"])

    assert result.exit_code == 0
    assert "Database initialised." in result.output
    with app.app_context():
        from libraryassembler.database import get_engine

        assert inspect(get_engine()).get_table_names() != []


def test_init_db_cli_can_be_run_again_on_an_existing_database(make_app):
    app = make_app()
    runner = app.test_cli_runner()
    runner.invoke(args=["init-db"])

    result = runner.invoke(args=["init-db"])

    assert result.exit_code == 0
    assert "Database initialised." in result.output
