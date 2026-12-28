"""Download clients: SABnzbd, qBittorrent and the fake behind one interface, and the connection test (#201, spec 4.6).

The answers are recorded in ``tests/fixtures/retrieval`` (invented names). A transport routes a request to a fixture
by what it asks, so each adapter is exercised against the shapes the real client sends and nothing touches a network.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.retrieval import clients, connections
from libraryassembler.retrieval.clients import ClientError, Qbittorrent, Sabnzbd
from libraryassembler.retrieval.fake import FakeClient
from libraryassembler.retrieval.http import Response, Unreachable
from libraryassembler.settings import service as settings

FIXTURES = Path(__file__).parent / "fixtures" / "retrieval"
ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
KEY = "leak-leak-leak-leak-5"  # low entropy on purpose: gitleaks reads a high-entropy "key" as a real one
PASSWORD = "leak-leak-leak-leak-6"


def fx(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture
def session(ready_app):
    session = get_session_factory(ready_app)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture(autouse=True)
def no_real_testers(monkeypatch):
    monkeypatch.setattr(connections, "TESTERS", {})


def sab(session, **extra):
    values = {"name": "SAB", "type": "sabnzbd", "url": "http://localhost:8080", "api_key": KEY}
    values.update(extra)
    return connections.add_client(session, ADMIN, **values)


def qbit(session, **extra):
    values = {"name": "qBit", "type": "qbittorrent", "url": "http://localhost:8081", "username": "admin",
              "password": PASSWORD}
    values.update(extra)
    return connections.add_client(session, ADMIN, **values)


class SabServer:
    """Answers SABnzbd's ``mode=`` calls from fixtures; ``overrides`` replaces the answer of one mode."""

    LINK = "https://indexer.example/getnzb/aaa111.nzb"

    def __init__(self, link_answer=None, **overrides):
        self.overrides, self.calls, self.fetched, self.uploads = overrides, [], [], []
        self.link_answer = link_answer or Response(200, b'<?xml version="1.0"?><nzb xmlns="http://example.test/nzb"/>')

    def __call__(self, method, url, headers, body):
        if "/api?" not in url:  # the library fetching a release's file from the indexer
            self.fetched.append(url)
            return self.link_answer
        if method == "POST":
            self.uploads.append((headers["Content-Type"], body))
        query = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
        self.calls.append(query)
        mode = query["mode"]
        if mode in self.overrides:
            answer = self.overrides[mode]
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, Response) else Response(200, fx(answer))
        table = {"version": "sab_version.json", "get_config": "sab_config.json", "get_cats": "sab_cats.json",
                 "addurl": "sab_add.json", "addfile": "sab_add.json", "queue": "sab_queue.json",
                 "history": "sab_history.json",
                 "set_config": "sab_ok.json"}
        return Response(200, fx(table[mode]))


class QbitServer:
    """qBittorrent's WebUI: logs in with the right password, then answers GETs and form posts from fixtures."""

    TORRENT = b"d8:announce20:http://tracker.example4:infod4:name4:teste6:lengthi1eee"

    def __init__(self, *, password=PASSWORD, banned=False, torrents="qbit_torrents.json",
                 categories="qbit_categories.json", add_answer=b"Ok.", v5=False, link_answer=None):
        self.password, self.banned, self.v5 = password, banned, v5
        self.link_answer, self.fetched, self.uploads = link_answer or Response(200, self.TORRENT), [], []
        self.torrents, self.categories, self.add_answer = torrents, categories, add_answer
        self.requests, self.logins, self._valid = [], 0, set()

    def __call__(self, method, url, headers, body):
        if "/api/v2" not in url:  # the library fetching a release's file from the indexer
            self.fetched.append(url)
            return self.link_answer
        if (headers.get("Content-Type") or "").startswith("multipart/"):
            self.uploads.append((headers["Content-Type"], body))
            body = None
        path = urlsplit(url).path.removeprefix("/api/v2")
        form = {key: value[0] for key, value in parse_qs((body or b"").decode()).items()}
        self.requests.append((method, path, dict(headers), form, urlsplit(url).query))
        assert headers["Referer"] == "http://localhost:8081"
        if path == "/auth/login":
            self.logins += 1
            if self.banned:
                return Response(403, b"Your IP address has been banned after too many failed authentication attempts.")
            if form.get("password") != self.password:
                return Response(200, b"Fails.")
            sid = f"{'QBT_SID_8081' if self.v5 else 'SID'}=session{self.logins}"
            self._valid.add(sid)
            cookie = {"Set-Cookie": f"{sid}; HttpOnly; SameSite=Lax; path=/"}
            return Response(204, b"", cookie) if self.v5 else Response(200, b"Ok.", cookie)
        if headers.get("Cookie") not in self._valid:
            return Response(403, b"Forbidden")
        if path == "/app/version":
            return Response(200, b"v4.6.2")
        if path == "/app/preferences":
            return Response(200, fx("qbit_preferences.json"))
        if path == "/torrents/categories":
            return Response(200, fx(self.categories))
        if path == "/torrents/createCategory":
            return Response(200, b"")
        if path == "/torrents/add":
            return Response(200, self.add_answer)
        if path == "/torrents/info":
            tag = parse_qs(urlsplit(url).query).get("tag", [None])[0]
            items = [item for item in json.loads(fx(self.torrents)) if tag is None or tag in item["tags"].split(",")]
            return Response(200, json.dumps(items).encode())
        if path == "/torrents/delete":
            return Response(200, b"")
        raise AssertionError(f"unexpected {method} {path}")


# --- SABnzbd ---------------------------------------------------------------------------------------------------------


def test_sabnzbd_gets_the_nzb_itself_and_uploads_it_in_the_libraries_category_and_returns_the_job_id(session):
    server = SabServer()

    handle = Sabnzbd(sab(session), server).add("http://127.0.0.1:9696/5/download?apikey=indexerkey",
                                               title="The Way of Kings", token="12")

    assert handle == "SABnzbd_nzo_abc123"
    assert server.fetched == ["http://127.0.0.1:9696/5/download?apikey=indexerkey"]  # the library fetched it
    call = server.calls[0]
    assert (call["mode"], call["cat"], call["nzbname"], call["output"]) == (
        "addfile", "libraryassembler", "The Way of Kings", "json")
    assert call["apikey"] == KEY and "name" not in call  # no link goes to SABnzbd, so no indexer key does either
    kind, body = server.uploads[0]
    assert kind.startswith("multipart/form-data; boundary=") and b'name="name"; filename="The Way of Kings.nzb"' in body
    assert b"<nzb" in body and b"indexerkey" not in body


@pytest.mark.parametrize("answer, setup, said", [
    (Response(404, b""), False, "HTTP 404"),
    (Response(403, b""), True, "refused the library's request"),
    (Response(200, b"<html><body>Login</body></html>"), False, "a web page"),
    (Unreachable("it did not answer in time"), True, "could not be fetched"),
])
def test_an_nzb_the_indexer_will_not_give_is_the_releases_problem_or_the_indexers(session, answer, setup, said):
    link = SabServer(link_answer=answer if isinstance(answer, Response) else None)
    if isinstance(answer, Unreachable):
        def link(method, url, headers, body, raising=answer):  # noqa: F811
            raise raising

    with pytest.raises(ClientError) as caught:
        Sabnzbd(sab(session), link).add("http://127.0.0.1:9696/5/download", title="T", token="1")

    assert (caught.value.setup, said in str(caught.value)) == (setup, True)


@pytest.mark.parametrize("handle, state, progress", [
    ("SABnzbd_nzo_abc123", "downloading", 0.43),
    ("SABnzbd_nzo_pausd1", "paused", 0.0),
    ("SABnzbd_nzo_queued", "queued", 0.0),
    ("SABnzbd_nzo_extr01", "downloading", 0.99),
    ("SABnzbd_nzo_nobody", "missing", 0.0),
])
def test_sabnzbd_status_reads_the_queue_then_the_history(session, handle, state, progress):
    status = Sabnzbd(sab(session), SabServer()).status(handle)

    assert (status.state, status.progress) == (state, progress)


def test_a_completed_job_says_where_it_is_and_a_failed_one_says_why(session):
    adapter = Sabnzbd(sab(session), SabServer())

    done = adapter.status("SABnzbd_nzo_done01")
    failed = adapter.status("SABnzbd_nzo_fail01")

    assert (done.state, done.size) == ("downloaded", 2411724)
    assert done.path == "/downloads/complete/The.Way.of.Kings.INVENTED"
    assert failed.state == "failed" and "Aborted, cannot be completed" in failed.message


def test_removing_a_job_asks_for_its_files_only_when_told_to(session):
    server = SabServer()
    adapter = Sabnzbd(sab(session), server)

    adapter.remove("SABnzbd_nzo_done01", with_data=True)
    adapter.remove("SABnzbd_nzo_done01", with_data=False)

    deletes = [(call["mode"], call["name"], call["value"], call["del_files"]) for call in server.calls]
    assert deletes == [("queue", "delete", "SABnzbd_nzo_done01", "1"), ("history", "delete", "SABnzbd_nzo_done01", "1"),
                       ("queue", "delete", "SABnzbd_nzo_done01", "0"), ("history", "delete", "SABnzbd_nzo_done01", "0")]


@pytest.mark.parametrize("answer, setup, said", [
    (Response(200, fx("sab_bad_key.json")), True, "API Key Incorrect"),
    (Response(401, b""), True, "refused the API key"),
    (Response(502, b""), True, "HTTP 502"),
    (Response(200, b"<html>not sab</html>"), True, "not JSON"),
    (Unreachable("it could not be reached"), True, "could not be reached"),
    (Response(200, fx("sab_add_bad.json")), False, "No NZB file found"),
])
def test_what_sabnzbd_refuses_is_a_setup_problem_or_the_releases_and_never_holds_the_key(session, answer, setup, said):
    adapter = Sabnzbd(sab(session), SabServer(addfile=answer))

    with pytest.raises(ClientError) as caught:
        adapter.add("https://x.example/a.nzb", title="T", token="1")

    assert (caught.value.setup, said in str(caught.value), KEY in str(caught.value)) == (setup, True, False)


# --- qBittorrent -----------------------------------------------------------------------------------------------------


def test_qbittorrent_uploads_the_torrent_file_it_fetched_not_the_indexers_link(session):
    """The first real grab: Prowlarr's link was on this machine's loopback, which qBittorrent (inside the VPN's network)
    could not reach, so every add was refused. The library fetches the file and hands qBittorrent the bytes."""
    server = QbitServer()

    handle = Qbittorrent(qbit(session), server).add("http://127.0.0.1:9696/5/download?apikey=indexerkey",
                                                    title='Dune "Part"', token="t9")

    assert handle == "la-t9" and server.fetched == ["http://127.0.0.1:9696/5/download?apikey=indexerkey"]
    kind, body = server.uploads[0]
    assert kind.startswith("multipart/form-data; boundary=") and QbitServer.TORRENT in body
    assert b'name="category"\r\n\r\nlibraryassembler' in body and b'name="tags"\r\n\r\nla-t9' in body
    assert b'name="torrents"; filename="Dune Part.torrent"' in body and b"indexerkey" not in body


def test_a_link_that_turns_out_to_be_a_magnet_goes_to_qbittorrent_as_one(session):
    server = QbitServer(link_answer=Response(302, b"", {"Location": "magnet:?xt=urn:btih:0123"}))

    Qbittorrent(qbit(session), server).add("http://127.0.0.1:9696/5/download", title="T", token="t8")

    add = next(request for request in server.requests if request[1] == "/torrents/add")
    assert add[3]["urls"] == "magnet:?xt=urn:btih:0123" and server.uploads == []


def test_a_torrent_link_that_gives_no_torrent_is_the_releases_problem(session):
    for answer in (Response(200, b"<html>not found</html>"), Response(200, b"just text"), Response(404, b"")):
        with pytest.raises(ClientError) as caught:
            Qbittorrent(qbit(session, name=f"q{answer.status}{len(answer.body)}"),
                        QbitServer(link_answer=answer)).add("http://127.0.0.1:9696/5/download", title="T", token="1")
        assert caught.value.setup is False


def test_qbittorrent_logs_in_once_and_adds_with_the_libraries_category_and_a_tag_that_is_the_handle(session):
    server = QbitServer()
    adapter = Qbittorrent(qbit(session), server)

    handle = adapter.add("magnet:?xt=urn:btih:0123", title="Way of Kings", token="t1")
    adapter.status(handle)

    assert handle == "la-t1" and server.logins == 1
    add = next(request for request in server.requests if request[1] == "/torrents/add")
    assert add[3] == {"urls": "magnet:?xt=urn:btih:0123", "category": "libraryassembler", "tags": "la-t1"}
    assert add[2]["Cookie"] == "SID=session1"
    assert PASSWORD not in repr([request[2:] for request in server.requests if request[1] != "/auth/login"])


@pytest.mark.parametrize("tag, state, extra", [
    ("la-t1", "downloading", {"progress": 0.37, "stalled": False}),
    ("la-t2", "downloaded", {"progress": 1.0, "path": "/downloads/Seeding INVENTED", "ratio": 0.8,
                             "seeding_seconds": 86400}),
    ("la-t3", "failed", {"message": "it reported an error"}),
    ("la-t4", "failed", {"message": "its files are missing"}),
    ("la-t5", "downloading", {"metadata_pending": True}),
    ("la-t6", "downloading", {"stalled": True, "progress": 0.2}),
    ("la-t7", "paused", {"progress": 0.1}),
    ("la-nobody", "missing", {}),
])
def test_qbittorrent_states_become_the_libraries_and_a_seeding_torrent_is_downloaded(session, tag, state, extra):
    status = Qbittorrent(qbit(session), QbitServer()).status(tag)

    assert status.state == state
    for name, value in extra.items():
        assert getattr(status, name) == value, name


def test_qbittorrent_5_answers_a_login_with_204_and_a_differently_named_cookie(session):
    """Recorded from qBittorrent 5.3.2 (the real client, 26 Dec): 204 with no body, the cookie QBT_SID_<port>."""
    server = QbitServer(v5=True)

    status = Qbittorrent(qbit(session), server).status("la-t1")

    assert status.state == "downloading" and server.logins == 1
    assert [request[2].get("Cookie") for request in server.requests if request[1] == "/torrents/info"] == [
        "QBT_SID_8081=session1"]


def test_a_login_the_client_refuses_or_a_ban_is_a_setup_problem_that_says_so(session):
    with pytest.raises(ClientError, match="refused the user name or password") as wrong:
        Qbittorrent(qbit(session), QbitServer(password="something else")).add("magnet:?x", title="T", token="1")
    with pytest.raises(ClientError, match="banned this address") as banned:
        Qbittorrent(qbit(session, name="other"), QbitServer(banned=True)).status("la-t1")

    assert wrong.value.setup and banned.value.setup
    assert PASSWORD not in str(wrong.value) + str(banned.value)


def test_an_expired_session_logs_in_again_and_repeats_the_call(session):
    server = QbitServer()
    adapter = Qbittorrent(qbit(session), server)
    adapter._cookie = "SID=stale"  # the client restarted since the last call

    status = adapter.status("la-t1")

    assert status.state == "downloading" and server.logins == 1
    assert [request[2].get("Cookie") for request in server.requests if request[1] == "/torrents/info"] == [
        "SID=stale", "SID=session1"]


def test_a_torrent_the_client_does_not_accept_is_the_releases_problem_not_the_setups(session):
    with pytest.raises(ClientError) as caught:
        Qbittorrent(qbit(session), QbitServer(add_answer=b"Fails.")).add("https://x.example/a.torrent", title="T",
                                                                         token="1")

    assert caught.value.setup is False


def test_removing_a_torrent_asks_for_its_data_only_when_told_and_a_missing_one_is_nothing(session):
    server = QbitServer()
    adapter = Qbittorrent(qbit(session), server)

    adapter.remove("la-t2", with_data=True)
    adapter.remove("la-t1", with_data=False)
    adapter.remove("la-nobody", with_data=True)

    deletes = [request[3] for request in server.requests if request[1] == "/torrents/delete"]
    assert deletes == [{"hashes": "bbbb222222222222222222222222222222222222", "deleteFiles": "true"},
                       {"hashes": "aaaa111111111111111111111111111111111111", "deleteFiles": "false"}]


def test_a_client_that_lets_a_trusted_address_in_needs_no_login(session):
    server = QbitServer()
    adapter = Qbittorrent(qbit(session, username=None, password=None), server)
    server._valid.add(None)  # no cookie is needed

    assert adapter.status("la-t1").state == "downloading" and server.logins == 0


# --- the fake --------------------------------------------------------------------------------------------------------


def test_the_fake_client_answers_the_interface_and_is_driven_by_the_test():
    fake = FakeClient()

    handle = fake.add("https://x.example/a.nzb", title="Dune", token="9")
    assert fake.status(handle).state == "queued" and fake.added[0]["token"] == "9"
    fake.progress(handle, 0.5)
    assert (fake.status(handle).state, fake.status(handle).progress) == ("downloading", 0.5)
    fake.finish(handle, "/downloads/complete/Dune", ratio=1.2, seeding_seconds=3600)
    done = fake.status(handle)
    assert (done.state, done.path, done.ratio) == ("downloaded", "/downloads/complete/Dune", 1.2)
    fake.remove(handle, with_data=True)
    assert fake.status(handle).state == "missing" and fake.removed == [(handle, True)]
    other = fake.add("https://x.example/b.nzb", title="Emma", token="10")
    fake.fail(other, "bad archive")
    assert fake.status(other).message == "bad archive"
    fake.unreachable = "it could not be reached"
    with pytest.raises(ClientError) as caught:
        fake.status(other)
    assert caught.value.setup is True


# --- path mappings -----------------------------------------------------------------------------------------------


def test_a_clients_path_is_mapped_or_passed_through_only_when_it_exists_here_and_has_no_mappings(session, tmp_path):
    client = sab(session)
    real = tmp_path / "complete" / "Dune"
    real.mkdir(parents=True)

    assert clients.library_path(client, str(real)) == str(real)  # no mappings and it exists here
    assert clients.library_path(client, "/nowhere/Dune") is None  # no mappings and it does not
    connections.add_mapping(session, ADMIN, client.id, "/downloads/complete", str(tmp_path / "complete"))
    session.refresh(client)
    assert clients.library_path(client, "/downloads/complete/Dune") == str(real)
    assert clients.library_path(client, str(real)) is None  # mappings exist, none matches: a setup problem
    assert clients.library_path(client, None) is None


# --- the connection test -----------------------------------------------------------------------------------------


def test_the_test_of_a_sabnzbd_passes_when_the_completed_folder_is_reachable_through_the_mapping(session, tmp_path):
    client = sab(session)
    (tmp_path / "complete").mkdir()
    connections.add_mapping(session, ADMIN, client.id, "/downloads/complete", str(tmp_path / "complete"))
    session.refresh(client)

    result = clients.test_client(session, client, transport=SabServer(get_cats="sab_cats_without.json"))

    assert result.ok is True
    assert any("Made the category “libraryassembler” in SABnzbd" in note for note in result.warnings)


def test_a_relative_completed_folder_is_a_note_not_a_failure(session):
    """SABnzbd 5.2 (the real client) reports ``Downloads/complete``: relative to its own folder, so unknowable here."""
    client = sab(session)
    server = SabServer(get_config=Response(200, b'{"config": {"misc": {"complete_dir": "Downloads/complete"}}}'))

    result = clients.test_client(session, client, transport=server)

    assert result.ok is True and any("relative to its own folder" in note for note in result.warnings)


def test_a_completed_folder_that_cannot_be_reached_fails_the_test_and_names_the_path(session, tmp_path):
    client = sab(session)
    connections.add_mapping(session, ADMIN, client.id, "/downloads/complete", str(tmp_path / "not-there"))
    session.refresh(client)

    result = clients.test_client(session, client, transport=SabServer())

    assert (result.ok, result.code) == (False, "connection_completed_folder_unreachable")
    assert result.details["path"] == str(tmp_path / "not-there")
    assert "completed folder" in reasons_sentence(result)


def reasons_sentence(result) -> str:
    from libraryassembler import reasons

    return reasons.sentence(result.code, result.details)


@pytest.mark.parametrize("make, server, said", [
    (sab, SabServer(version=Response(200, fx("sab_bad_key.json"))), "API Key Incorrect"),
    (sab, SabServer(version=Unreachable("it could not be reached (ConnectionRefusedError)")), "ConnectionRefusedError"),
    (qbit, QbitServer(password="other"), "refused the user name or password"),
])
def test_a_client_that_cannot_be_reached_or_refuses_fails_the_test_with_its_words_and_no_secret(
        session, make, server, said):
    client = make(session)

    result = clients.test_client(session, client, transport=server)

    assert (result.ok, result.code) == (False, "connection_client_unreachable")
    assert said in result.details["error"] and KEY not in repr(result) and PASSWORD not in repr(result)


def test_the_test_of_a_qbittorrent_makes_the_category_and_warns_when_a_root_is_on_another_filesystem(
        session, tmp_path, monkeypatch):
    client = qbit(session)
    complete, root = tmp_path / "downloads", tmp_path / "books"
    complete.mkdir()
    root.mkdir()
    connections.add_mapping(session, ADMIN, client.id, "/downloads", str(complete))
    session.refresh(client)
    settings.change(session, ADMIN, {"books_root": str(root)})
    server = QbitServer(categories="qbit_categories_empty.json")

    same = clients.test_client(session, client, transport=server)
    assert same.ok and any("Made the category" in note for note in same.warnings)
    assert not any("hardlinked" in note for note in same.warnings)
    created = [request for request in server.requests if request[1] == "/torrents/createCategory"]
    assert created and created[0][3]["category"] == "libraryassembler"

    real_stat = os.stat

    def other_device(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if str(path) == str(root):
            return os.stat_result((result.st_mode, result.st_ino, result.st_dev + 1, *result[3:]))
        return result

    monkeypatch.setattr(os, "stat", other_device)
    different = clients.test_client(session, client, transport=QbitServer())
    assert different.ok and any("copied, not hardlinked, into the ebook root" in note for note in different.warnings)


def test_saving_a_client_runs_its_test_and_a_failing_one_is_saved_off_with_the_reason(session):
    clients.register()
    connections.TESTERS["sabnzbd"] = lambda s, item: clients.test_client(
        s, item, transport=SabServer(version=Response(200, fx("sab_bad_key.json"))))

    added = sab(session)

    assert added.state == "off" and added.reason_code == "connection_client_unreachable"
    assert "API Key Incorrect" in connections.page(session)["why"](added)
    assert KEY not in connections.page(session)["why"](added)


def test_a_finished_torrent_with_no_content_path_is_its_own_files_never_the_whole_download_folder(session):
    """qBittorrent's save_path is the folder every download goes into. Falling back to it would take in whatever else is
    there (#259): the torrent's own place is its save path and its name."""
    adapter = Qbittorrent(qbit(session), QbitServer(torrents="qbit_torrents_no_content_path.json"))

    named = adapter.status("la-n1")

    assert named.state == "downloaded" and named.path == "/downloads/Dune INVENTED"


def test_a_finished_torrent_that_gives_neither_a_content_path_nor_a_name_has_no_path_at_all(session):
    adapter = Qbittorrent(qbit(session), QbitServer(torrents="qbit_torrents_no_content_path.json"))

    unnamed = adapter.status("la-n2")

    assert unnamed.state == "downloaded" and unnamed.path is None
