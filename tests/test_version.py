"""The running version: the commit's date and short id, set at build time and never typed in.

It reads like Plant Dashboard's: ``2026-12-22 (80c69d8)``. A build stamps it from the commit it builds, CI from
``GITHUB_SHA``; the app shows it in the layout's footer and in the API's health answer.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import libraryassembler
import pytest
from click.testing import CliRunner
from libraryassembler import version
from libraryassembler.cli import cli
from libraryassembler.version import UNKNOWN, Version

ROOT = Path(libraryassembler.__file__).resolve().parents[2]
TEXT = re.compile(r"\d{4}-\d{2}-\d{2} \([0-9a-f]{7}\)")


@pytest.fixture(autouse=True)
def fresh_version():
    version.current.cache_clear()
    yield
    version.current.cache_clear()


def git_repo(path: Path, date: str = "2026-12-22T09:30:00+00:00") -> str:
    """A throwaway repository with one commit made on ``date``; returns the commit id."""
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date, "GIT_CONFIG_GLOBAL": "/dev/null"}

    def run(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(path), *args], env=env, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    path.mkdir(parents=True, exist_ok=True)
    run("init", "-q")
    run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x")
    return run("rev-parse", "HEAD")


# --- the value ----------------------------------------------------------------------------------------------------


def test_the_version_reads_as_a_date_and_a_short_commit():
    assert Version("2026-12-22", "80c69d8").text == "2026-12-22 (80c69d8)"
    assert str(Version("2026-12-22", "80c69d8")) == "2026-12-22 (80c69d8)"


def test_a_build_that_could_not_be_told_what_it_is_says_unknown():
    assert Version(UNKNOWN, UNKNOWN).text == "unknown"


# --- from git, as CI and a developer's checkout see it ------------------------------------------------------------


def test_a_checkout_gives_the_commits_date_and_short_id(tmp_path):
    commit = git_repo(tmp_path / "checkout", "2026-12-22T09:30:00+00:00")

    found = version.from_git(tmp_path / "checkout", environ={})

    assert found == Version("2026-12-22", commit[:7])


def test_the_date_is_the_commits_so_a_commit_always_reads_the_same(tmp_path):
    git_repo(tmp_path / "a", "2026-03-01T23:30:00+00:00")

    assert version.from_git(tmp_path / "a", environ={}).date == "2026-03-01"


def test_ci_names_its_commit_in_github_sha_and_that_wins(tmp_path):
    git_repo(tmp_path / "checkout")

    found = version.from_git(tmp_path / "checkout", environ={"GITHUB_SHA": "abcdef1234567890"})

    assert found.commit == "abcdef1"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", found.date)


def test_a_folder_that_is_not_a_checkout_has_no_version_from_git(tmp_path):
    assert version.from_git(tmp_path, environ={}) is None


# --- the stamp a build writes -------------------------------------------------------------------------------------


def test_a_stamp_round_trips(tmp_path):
    path = tmp_path / "_build_info.json"

    version.write_stamp(Version("2026-12-22", "80c69d8"), path)

    assert json.loads(path.read_text()) == {"date": "2026-12-22", "commit": "80c69d8"}
    assert version.read_stamp(path) == Version("2026-12-22", "80c69d8")


@pytest.mark.parametrize("content", ["", "not json", "{}", '{"date": "2026-12-22"}', "[]"])
def test_a_missing_or_broken_stamp_is_no_stamp(tmp_path, content):
    path = tmp_path / "_build_info.json"
    path.write_text(content)

    assert version.read_stamp(path) is None
    assert version.read_stamp(tmp_path / "absent.json") is None


def test_the_stamp_wins_over_git(tmp_path, monkeypatch):
    stamp = tmp_path / "_build_info.json"
    version.write_stamp(Version("2026-01-02", "1234567"), stamp)
    monkeypatch.setattr(version, "STAMP", stamp)

    assert version.current().text == "2026-01-02 (1234567)"


def test_with_no_stamp_the_running_version_comes_from_git(tmp_path, monkeypatch):
    commit = git_repo(tmp_path, "2026-12-22T09:30:00+00:00")
    monkeypatch.setattr(version, "STAMP", tmp_path / "absent.json")
    monkeypatch.setattr(version, "PACKAGE", tmp_path)
    monkeypatch.delenv("GITHUB_SHA", raising=False)

    assert version.current() == Version("2026-12-22", commit[:7])


def test_with_neither_the_running_version_is_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(version, "STAMP", tmp_path / "absent.json")
    monkeypatch.setattr(version, "from_git", lambda: None)

    assert version.current().text == "unknown"


def test_the_stamp_command_writes_the_stamp_from_the_commit_being_built(tmp_path, monkeypatch):
    stamp = tmp_path / "_build_info.json"
    monkeypatch.setattr(version, "STAMP", stamp)
    monkeypatch.setattr(version, "from_git", lambda: Version("2026-12-22", "80c69d8"))

    result = CliRunner().invoke(cli, ["stamp-version"])

    assert result.exit_code == 0
    assert version.read_stamp(stamp) == Version("2026-12-22", "80c69d8")
    assert "stamped 2026-12-22 (80c69d8)" in result.output


def test_the_stamp_command_fails_loudly_when_it_cannot_tell_the_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(version, "STAMP", tmp_path / "_build_info.json")
    monkeypatch.setattr(version, "from_git", lambda: None)

    result = CliRunner().invoke(cli, ["stamp-version"])

    assert result.exit_code != 0
    assert "cannot stamp" in result.output
    assert not (tmp_path / "_build_info.json").exists()


def test_a_stamped_build_then_reports_what_it_was_stamped_with(tmp_path, monkeypatch):
    git_repo(tmp_path / "src")
    monkeypatch.setattr(version, "STAMP", tmp_path / "_build_info.json")
    monkeypatch.setattr(version, "PACKAGE", tmp_path / "src")
    monkeypatch.delenv("GITHUB_SHA", raising=False)

    assert CliRunner().invoke(cli, ["stamp-version"]).exit_code == 0
    monkeypatch.setattr(version, "PACKAGE", tmp_path / "nowhere")  # the build is shipped without its git history
    version.current.cache_clear()

    assert TEXT.fullmatch(version.current().text)


def test_the_stamp_is_never_committed_and_is_shipped_in_the_package():
    gitignore = (ROOT / ".gitignore").read_text()
    pyproject = (ROOT / "pyproject.toml").read_text()

    assert "src/libraryassembler/_build_info.json" in gitignore
    assert '"_build_info.json"' in pyproject


# --- where the app shows it ---------------------------------------------------------------------------------------


@pytest.fixture
def known_version(monkeypatch):
    monkeypatch.setattr(version, "current", lambda: Version("2026-12-22", "80c69d8"))


def test_every_page_ends_with_the_version_in_the_footer(signed_in_client, known_version):
    html = signed_in_client.get("/").get_data(as_text=True)

    assert '<footer class="build-info"><small>Version 2026-12-22 (80c69d8)</small></footer>' in html
    assert html.index("Local service is running.") < html.index("Version 2026-12-22")


def test_the_footer_is_outside_the_main_content_and_after_it(signed_in_client, known_version):
    html = signed_in_client.get("/").get_data(as_text=True)

    assert html.index("</main>") < html.index("<footer")


def test_a_refusal_page_or_error_page_made_on_the_layout_would_carry_it_too(make_app, known_version, open_routes):
    app = make_app("footer")

    @app.get("/_test/page")
    def page():
        from flask import render_template_string

        return render_template_string('{% extends "base.html" %}{% block content %}<p>x</p>{% endblock %}')

    open_routes(app)

    assert "Version 2026-12-22 (80c69d8)" in app.test_client().get("/_test/page").get_data(as_text=True)


def test_the_health_answer_carries_the_version(client, known_version):
    body = client.get("/api/v1/health").get_json()

    assert body == {"status": "ok", "version": "2026-12-22 (80c69d8)"}


def test_the_health_version_is_in_the_openapi_document(client):
    schema = client.get("/api/v1/openapi.json").get_json()["components"]["schemas"]
    health = next(model for name, model in schema.items() if name.startswith("HealthResponse"))

    assert "version" in health["properties"]
    assert "version" in health["required"]


def test_the_command_line_shows_the_running_version(known_version):
    result = CliRunner().invoke(cli, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == "2026-12-22 (80c69d8)"


def test_the_real_running_version_has_the_shape_unless_nobody_stamped_a_build():
    text = version.current().text

    assert TEXT.fullmatch(text) or text == "unknown"


@pytest.mark.skipif(not os.getenv("GITHUB_SHA"), reason="only CI names its commit")
def test_in_ci_the_running_version_is_the_commit_ci_is_building():
    assert version.current().commit == os.environ["GITHUB_SHA"][:7]
