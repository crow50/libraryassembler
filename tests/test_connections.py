"""Indexers, download clients and path mappings: the connections retrieval uses (#199, spec 4.6, slice 8).

The ticket's tests: an admin can add, edit, switch off and remove each; secrets are never shown, returned, recorded or
logged; a plain member has no Downloading settings; each change shows in History; the checklist item turns done.
"""
from __future__ import annotations

import html
import logging
import re

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.library import checklist
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Entity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, EntityKind, Through
from libraryassembler.retrieval import connections
from libraryassembler.retrieval.connections import TestResult
from libraryassembler.retrieval.models import DownloadClient, PathMapping
from sqlalchemy import select

ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
SECRET = "leak-leak-leak-leak-1"  # low entropy on purpose: gitleaks reads a high-entropy "key" as a real one
PASSWORD = "leak-leak-leak-leak-2"


class _Refused:
    def __init__(self, code):
        self.code = code
        self.refusal = None

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        from libraryassembler.refusal import Refusal

        assert isinstance(error, Refusal), f"expected a refusal, got {error!r}"
        assert error.code == self.code, error.code
        self.refusal = error
        return True


def refused(code):
    return _Refused(code)


@pytest.fixture
def session(ready_app):
    session = get_session_factory(ready_app)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture(autouse=True)
def no_testers(monkeypatch):
    """Whatever adapters exist, these tests are about the records: a fresh table of testers each time."""
    monkeypatch.setattr(connections, "TESTERS", {})


def indexer(session, **extra):
    values = {"name": "Library Usenet", "protocol": "usenet", "url": "https://indexer.example/api",
              "api_key": SECRET}
    values.update(extra)
    return connections.add_indexer(session, ADMIN, **values)


def client(session, **extra):
    values = {"name": "SAB", "type": "sabnzbd", "url": "http://localhost:8080", "api_key": SECRET}
    values.update(extra)
    return connections.add_client(session, ADMIN, **values)


# --- indexers --------------------------------------------------------------------------------------------------------


def test_an_indexer_is_added_untested_with_the_default_categories_and_edited_and_switched_off(session):
    added = indexer(session, name="  Library   Usenet ")

    assert (added.name, added.state, added.source, added.priority) == ("Library Usenet", "untested", "hand", 25)
    assert added.categories == {"book": [7020], "audiobook": [3030]}
    assert added.url == "https://indexer.example/api" and added.automatic and added.interactive

    edited = connections.edit_indexer(session, ADMIN, added.id, name="Usenet", url="https://i.example/api/",
                                      priority="10", book_categories="7020, 7000", audiobook_categories="3030",
                                      automatic=False)
    assert (edited.name, edited.url, edited.priority) == ("Usenet", "https://i.example/api", 10)
    assert edited.automatic is False
    assert edited.categories == {"book": [7020, 7000], "audiobook": [3030]}
    assert edited.api_key == SECRET  # a key left out is kept

    off = connections.set_indexer_enabled(session, ADMIN, added.id, False)
    assert off.state == "off" and off.reason_code == "connection_off_by_admin"
    assert "switched off by an admin" in history.reasons.sentence(off.reason_code, off.reason_details)
    on = connections.set_indexer_enabled(session, ADMIN, added.id, True)
    assert on.state == "untested" and on.reason_code is None

    connections.remove_indexer(session, ADMIN, added.id)
    assert connections.indexers(session) == []


def test_a_torrent_indexer_keeps_a_seed_goal_and_a_usenet_one_does_not(session):
    torrent = indexer(session, name="Torrents", protocol="torrent", seed_ratio="2", seed_days="3")
    usenet = indexer(session, name="Usenet", seed_ratio="2", seed_days="3")

    assert (torrent.seed_ratio, torrent.seed_days) == (2.0, 3)
    assert (usenet.seed_ratio, usenet.seed_days) == (None, None)
    cleared = connections.edit_indexer(session, ADMIN, torrent.id, seed_ratio="", seed_days="")
    assert (cleared.seed_ratio, cleared.seed_days) == (None, None)  # empty means the household's goal


@pytest.mark.parametrize("field, value, problem", [
    ("name", "   ", "cannot be empty"),
    ("url", "ftp://indexer.example", "must start with http"),
    ("url", "https://user:pw@indexer.example/api", "must not hold a login"),
    ("url", "https://indexer.example/api?apikey=abc", "must not have a query"),
    ("url", "not a url", "must start with http"),
    ("priority", "99", "from 1 to 50"),
    ("priority", "soon", "whole number"),
    ("protocol", "carrier-pigeon", "usenet or torrent"),
    ("book_categories", "seven", "category numbers"),
])
def test_what_is_typed_wrongly_is_refused_before_anything_is_written(session, field, value, problem):
    with refused("connection_invalid") as caught:
        indexer(session, **{field: value})

    assert problem in caught.refusal.detail
    assert connections.indexers(session) == []


def test_two_connections_cannot_share_a_name_and_an_unknown_one_is_not_found(session):
    first = indexer(session)

    with refused("connection_name_taken"):
        indexer(session, url="https://other.example/api")
    other = indexer(session, name="Other")
    with refused("connection_name_taken"):
        connections.edit_indexer(session, ADMIN, other.id, name="Library Usenet")
    with refused("connection_not_found"):
        connections.get_indexer(session, 999)
    assert connections.edit_indexer(session, ADMIN, first.id, name="Library Usenet").name == "Library Usenet"


def test_an_indexer_read_from_prowlarr_is_not_deleted_and_one_gone_from_it_cannot_be_switched_on(session):
    read = connections.add_indexer(session, ADMIN, name="Prowlarr one", protocol="usenet",
                                   url="http://prowlarr:9696/3", api_key=SECRET, source="prowlarr", prowlarr_id=3)

    with refused("connection_from_prowlarr"):
        connections.remove_indexer(session, ADMIN, read.id)
    read.gone_from_prowlarr = True
    connections.set_indexer_enabled(session, ADMIN, read.id, False)
    with refused("connection_gone"):
        connections.set_indexer_enabled(session, ADMIN, read.id, True)


# --- clients and mappings --------------------------------------------------------------------------------------------


def test_a_client_is_added_edited_switched_off_and_removed_with_its_mappings(session):
    added = client(session)
    assert (added.category, added.enabled, added.state, added.priority) == ("libraryassembler", True, "untested", 25)

    qbit = client(session, name="qBit", type="qbittorrent", url="http://localhost:8081", api_key=None,
                  username="admin", password=PASSWORD, category="books")
    assert (qbit.username, qbit.password, qbit.category) == ("admin", PASSWORD, "books")
    assert qbit.protocol.value == "torrent"
    edited = connections.edit_client(session, ADMIN, qbit.id, priority="5", category="library", password="")
    assert (edited.priority, edited.category, edited.password) == (5, "library", PASSWORD)  # blank keeps it
    assert [item.name for item in connections.clients(session)] == ["qBit", "SAB"]  # lowest priority first

    mapping = connections.add_mapping(session, ADMIN, added.id, "/downloads/complete/", "/srv/dl")
    assert (mapping.client_path, mapping.library_path) == ("/downloads/complete", "/srv/dl")
    with refused("connection_invalid") as caught:
        connections.add_mapping(session, ADMIN, added.id, "/downloads/complete", "/elsewhere")
    assert "already has a mapping" in caught.refusal.detail
    with refused("connection_invalid"):
        connections.add_mapping(session, ADMIN, added.id, "downloads", "/srv/dl")

    off = connections.set_client_enabled(session, ADMIN, added.id, False)
    assert (off.enabled, off.state, off.reason_code) == (False, "off", "connection_off_by_admin")

    connections.remove_client(session, ADMIN, added.id)
    assert [item.name for item in connections.clients(session)] == ["qBit"]
    assert session.scalars(select(PathMapping)).all() == []


def test_a_client_with_grabs_in_progress_cannot_be_removed_and_the_refusal_lists_them(session, monkeypatch):
    busy = client(session)
    monkeypatch.setattr(connections, "grabs_in_progress", lambda session, one: ["“Dune”", "“Emma”"])

    with refused("client_in_use") as caught:
        connections.remove_client(session, ADMIN, busy.id)

    assert "“Dune”, “Emma”" in caught.refusal.detail
    assert session.get(DownloadClient, busy.id) is not None


def test_a_path_is_mapped_by_the_longest_matching_prefix_and_a_missing_mapping_is_none(session):
    one = client(session)
    connections.add_mapping(session, ADMIN, one.id, "/downloads", "/srv/dl")
    connections.add_mapping(session, ADMIN, one.id, "/downloads/books", "/mnt/books")
    session.refresh(one)

    assert connections.map_path(one, "/downloads/books/Dune/Dune.epub") == "/mnt/books/Dune/Dune.epub"
    assert connections.map_path(one, "/downloads/audio/Dune") == "/srv/dl/audio/Dune"
    assert connections.map_path(one, "/downloads") == "/srv/dl"
    assert connections.map_path(one, "/downloadsX/Dune") is None
    assert connections.map_path(one, "/elsewhere/Dune") is None


# --- tests of a connection -------------------------------------------------------------------------------------------


def test_a_failing_test_still_saves_the_connection_switched_off_with_the_reason(session):
    connections.register_tester("indexer", lambda session, item: TestResult(
        False, "connection_off_failed_test_on_save", {"connection": item.name, "error": "401 Unauthorized"}))

    added = indexer(session)

    assert added.state == "off" and added.reason_code == "connection_off_failed_test_on_save"
    assert "401 Unauthorized" in history.reasons.sentence(added.reason_code, added.reason_details)
    connections.register_tester("indexer", lambda session, item: TestResult(True))
    assert connections.test(session, ADMIN, "indexer", added.id).ok
    assert (added.state, added.reason_code) == ("active", None)


def test_testing_says_nothing_when_the_adapter_is_not_built_and_a_member_cannot_try(session):
    added = indexer(session)

    assert connections.test(session, ADMIN, "indexer", added.id) is None
    with refused("role_admin_only"):
        connections.test(session, SAM, "indexer", added.id)


# --- who may --------------------------------------------------------------------------------------------------------


def test_a_plain_member_cannot_change_any_connection(session):
    one, other = indexer(session), client(session)

    for action in (lambda: connections.add_indexer(session, SAM, name="X", protocol="usenet", url="http://x.example"),
                   lambda: connections.edit_indexer(session, SAM, one.id, name="Y"),
                   lambda: connections.set_indexer_enabled(session, SAM, one.id, False),
                   lambda: connections.remove_indexer(session, SAM, one.id),
                   lambda: connections.add_client(session, SAM, name="X", type="sabnzbd", url="http://x.example"),
                   lambda: connections.edit_client(session, SAM, other.id, name="Y"),
                   lambda: connections.add_mapping(session, SAM, other.id, "/a", "/b"),
                   lambda: connections.remove_client(session, SAM, other.id)):
        with refused("role_admin_only"):
            action()


# --- History and secrets ---------------------------------------------------------------------------------------------


def changes_of(session, subject):
    return [entity.attributes for entity in session.scalars(
        select(Entity).where(Entity.kind == EntityKind.SETTING.value, Entity.subject_id == subject)
        .order_by(Entity.id))]


def test_every_change_is_recorded_without_a_secret_in_it(session):
    added = indexer(session)
    connections.edit_indexer(session, ADMIN, added.id, api_key="a-brand-new-secret-key", priority=3)
    connections.set_indexer_enabled(session, ADMIN, added.id, False)
    one = client(session, password=PASSWORD)
    connections.add_mapping(session, ADMIN, one.id, "/dl", "/srv")
    connections.edit_client(session, ADMIN, one.id, password="another-password-value")
    connections.remove_client(session, ADMIN, one.id)
    session.flush()

    log = changes_of(session, f"indexer:{added.id}")
    assert [item["login_changed"] for item in log] == [True, True, False]
    assert log[1]["new"] == {"priority": 3} and log[1]["old"] == {"priority": 25}
    assert log[2]["new"]["state"] == "off"
    client_log = changes_of(session, f"client:{one.id}")
    assert [item["login_changed"] for item in client_log] == [True, False, True, False]
    assert client_log[1]["new"] == {"path_mapping_added": ["/dl", "/srv"]}
    assert client_log[-1]["new"] == {"removed": True}
    everything = repr([entity.attributes for entity in session.scalars(select(Entity))])
    for secret in (SECRET, PASSWORD, "a-brand-new-secret-key", "another-password-value"):
        assert secret not in everything
    kinds = {item.kind for item in history.activity_log(session).items}
    assert ActivityKind.SETTINGS_CHANGE.value in kinds


# --- the page --------------------------------------------------------------------------------------------------------


def text(response):
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def house(ready_app, add_member, sign_in, csrf_token):
    add_member(ready_app, "Ana", role="admin")
    add_member(ready_app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = ready_app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return ready_app, browsers, csrf_token


def post(browser, csrf_token, path, **data):
    response = browser.post(path, data={"csrf_token": csrf_token(browser, "/settings/downloading"), **data})
    assert response.status_code == 303, response.get_data(as_text=True)[:300]
    return text(browser.get(response.headers["Location"]))


def test_the_downloading_page_adds_edits_switches_and_removes_and_never_shows_a_secret(house, caplog):
    app, browsers, token = house
    ana = browsers["Ana"]
    caplog.set_level(logging.DEBUG)

    page = text(ana.get("/settings/downloading"))
    assert "No indexer yet" in page and "No download client yet" in page and "Prowlarr API key" in page

    said = post(ana, token, "/settings/downloading/indexers", name="Usenet", protocol="usenet",
                url="https://i.example/api", api_key=SECRET, priority="10", automatic="on", interactive="on")
    assert "Added the indexer “Usenet”." in said and "has not been tried yet" in said
    page = text(ana.get("/settings/downloading"))
    assert "Usenet" in page and "not tried yet" in page and SECRET not in page and "Set." in page

    post(ana, token, "/settings/downloading/clients", name="SAB", type="sabnzbd", url="http://localhost:8080",
         api_key=SECRET, priority="25")
    post(ana, token, "/settings/downloading/clients/1/mappings", client_path="/dl", library_path="/srv/dl")
    page = text(ana.get("/settings/downloading"))
    assert "/dl" in page and "/srv/dl" in page and SECRET not in page

    refusal = post(ana, token, "/settings/downloading/indexers", name="Usenet", protocol="usenet",
                   url="https://i2.example/api")
    assert "There is already a connection called “Usenet”" in refusal
    assert "must start with http" in post(ana, token, "/settings/downloading/clients", name="X", type="sabnzbd",
                                          url="localhost")

    assert "“Usenet” is off." in post(ana, token, "/settings/downloading/indexers/1/switch", enabled="0")
    assert "switched off by an admin" in text(ana.get("/settings/downloading"))
    assert "Removed the indexer." in post(ana, token, "/settings/downloading/indexers/1/remove")
    assert "nothing to test it with yet" in post(ana, token, "/settings/downloading/clients/1/test")
    assert "Removed the download client" in post(ana, token, "/settings/downloading/clients/1/remove")
    assert SECRET not in caplog.text and SECRET not in text(ana.get("/history"))


def test_the_prowlarr_key_is_a_write_only_setting(house):
    app, browsers, token = house
    ana = browsers["Ana"]

    ana.post("/settings/downloading", data={"csrf_token": token(ana, "/settings/downloading"),
                                            "prowlarr_url": "http://localhost:9696/", "prowlarr_api_key": SECRET,
                                            "stall_timeout_hours": "24", "retry_cap": "5",
                                            "max_concurrent_grabs": "3", "seed_ratio": "1", "seed_days": "7",
                                            "follow_sync_days": "7", "follow_batch_threshold": "10"})

    page = text(ana.get("/settings/downloading"))
    assert "http://localhost:9696/" in page and SECRET not in page
    assert re.search(r'id="state-prowlarr_api_key">Set\.', page)
    bad = ana.post("/settings/downloading", data={"csrf_token": token(ana, "/settings/downloading"),
                                                  "prowlarr_url": "ftp://x", "stall_timeout_hours": "24",
                                                  "retry_cap": "5", "max_concurrent_grabs": "3", "seed_ratio": "1",
                                                  "seed_days": "7", "follow_sync_days": "7",
                                                  "follow_batch_threshold": "10"})
    assert "must start with http" in text(ana.get(bad.headers["Location"]))


def test_a_plain_member_is_refused_the_downloading_page_and_every_post_on_it(house):
    app, browsers, token = house
    sam = browsers["Sam"]

    assert sam.get("/settings/downloading").status_code == 403
    posted = sam.post("/settings/downloading/indexers", data={"csrf_token": token(sam, "/account"), "name": "X",
                                                              "protocol": "usenet", "url": "https://x.example"})
    assert posted.status_code == 403


def test_the_checklist_item_turns_done_with_one_client_and_one_indexer_that_are_not_off(session):
    assert connections.ready(session) is False
    indexer(session)
    assert connections.ready(session) is False
    other = client(session)
    assert connections.ready(session) is True
    done = {entry.key: entry for entry in checklist.items(session)}["downloading"]
    assert done.done and done.unavailable is None and done.link == "/settings/downloading"
    connections.set_client_enabled(session, ADMIN, other.id, False)
    assert connections.ready(session) is False
