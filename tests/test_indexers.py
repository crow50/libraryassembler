"""Indexers: Newznab and Torznab searches, Prowlarr reading, backoff and the connection test (#200, spec 4.6).

The responses are recorded in ``tests/fixtures/retrieval`` (names invented to follow real patterns; never a name from
the household's own searches). Nothing here touches the network except one test that talks to a throwaway server of
its own on the loopback address.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from libraryassembler import workers
from libraryassembler.database import get_session_factory
from libraryassembler.ingestion import dropfolder
from libraryassembler.library.kinds import MediaKind
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import Activity
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.retrieval import connections, http, indexers
from libraryassembler.retrieval.http import Response, Unreachable
from libraryassembler.retrieval.models import Indexer
from libraryassembler.settings import service as settings
from sqlalchemy import select

FIXTURES = Path(__file__).parent / "fixtures" / "retrieval"
ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
KEY = "leak-leak-leak-leak-3"  # low entropy on purpose: gitleaks reads a high-entropy "key" as a real one
PROWLARR_KEY = "leak-leak-leak-leak-4"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class Transport:
    """A scripted transport: each request is answered from the list in order (the last answer repeats)."""

    def __init__(self, *answers: Response | Exception) -> None:
        self.answers, self.requests = list(answers), []

    def __call__(self, method, url, headers, body):
        self.requests.append((method, url, dict(headers)))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def ok(name: str, status: int = 200) -> Response:
    return Response(status, fixture(name))


class Routed:
    """Answers a capabilities request with one fixture and a search with another, whichever indexer asks."""

    def __init__(self, caps="caps_book.xml", search="search_newznab.xml") -> None:
        self.caps, self.search, self.requests = caps, search, []

    def __call__(self, method, url, headers, body):
        self.requests.append(url)
        return ok(self.caps if "t=caps" in url else self.search)


class NoWait(indexers.Pacer):
    def wait(self, key, gap=indexers.MIN_GAP_SECONDS):
        self.waited = getattr(self, "waited", 0) + 1


@pytest.fixture
def session(ready_app):
    session = get_session_factory(ready_app)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture(autouse=True)
def no_real_testers(monkeypatch):
    monkeypatch.setattr(connections, "TESTERS", {})


def add(session, **extra) -> Indexer:
    values = {"name": "Usenet", "protocol": "usenet", "url": "https://indexer.example/api", "api_key": KEY}
    values.update(extra)
    return connections.add_indexer(session, ADMIN, **values)


# --- parsing what an indexer sends -----------------------------------------------------------------------------------


def test_caps_say_whether_a_book_search_takes_a_title_and_an_author():
    caps = indexers.parse_caps(fixture("caps_book.xml"))

    assert (caps.limit_default, caps.limit_max, caps.book_search, caps.search) == (50, 100, True, True)
    assert caps.book_params == ("q", "title", "author") and 7020 in caps.categories and 3030 in caps.categories
    plain = indexers.parse_caps(fixture("caps_plain.xml"))
    assert (plain.book_search, plain.limit_default, plain.limit_max) == (False, 100, 200)


def test_a_newznab_feed_becomes_candidates_and_an_item_with_no_title_or_link_is_skipped():
    found = indexers.parse_search(fixture("search_newznab.xml"), "usenet")

    assert [item.title for item in found] == [
        "Sanderson.Brandon.-.The.Way.of.Kings.(2010).EPUB-INVENTED",
        "The Way of Kings - Brandon Sanderson [Part 01 of 45] [MP3 64kbps] INVENTED"]
    first, second = found
    assert first.link == "https://indexer.example/getnzb/aaa111.nzb" and first.size == 2411724
    assert first.categories == (7000, 7020) and first.password == 0 and first.grabs == 41
    assert first.guid == "https://indexer.example/details/aaa111" and first.protocol == "usenet"
    assert first.published == datetime(2026, 12, 21, 10, 15, tzinfo=timezone.utc)
    assert (second.categories, second.password, second.size) == ((3030,), 2, 1234567890)


def test_a_torznab_feed_gives_seeders_an_infohash_a_magnet_and_the_indexers_own_seed_goal():
    first, second = indexers.parse_search(fixture("search_torznab.xml"), "torrent")

    assert (first.seeders, first.peers, first.infohash) == (12, 15, "abcdef0123456789abcdef0123456789abcdef01")
    assert (first.minimum_ratio, first.minimum_seed_seconds, first.size) == (1.5, 172800, 2400000)
    assert second.link.startswith("magnet:?xt=urn:btih:") and second.seeders == 0 and second.published is None


@pytest.mark.parametrize("name, severity", [("error_100.xml", "auth"), ("error_101.xml", "suspended"),
                                            ("error_500.xml", "transient")])
def test_an_error_element_is_classified_by_its_code(name, severity):
    with pytest.raises(indexers.IndexerError) as caught:
        indexers.parse_search(fixture(name), "usenet")

    assert caught.value.severity == severity


@pytest.mark.parametrize("data", [b"<rss><channel", b"not xml at all", b"",
                                  b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss>&a;</rss>'])
def test_a_document_that_cannot_be_read_is_an_indexer_error_not_a_crash(data):
    with pytest.raises(indexers.IndexerError):
        indexers.parse_search(data, "usenet")


# --- searching -------------------------------------------------------------------------------------------------------


def test_a_book_search_is_used_when_advertised_with_the_kinds_categories_and_the_key_in_the_query(session):
    indexer = add(session)
    transport = Transport(ok("caps_book.xml"), ok("search_newznab.xml"))

    done = indexers.search_one(session, indexer, MediaKind.BOOK, "The Way of Kings", "Brandon Sanderson", now=NOW,
                               transport=transport, pacer=NoWait())

    assert len(done.candidates) == 2 and done.skipped is None
    caps_call, search_call = (parse_qs(urlsplit(url).query) for _, url, _ in transport.requests)
    assert caps_call == {"t": ["caps"], "apikey": [KEY]}
    assert search_call["t"] == ["book"] and search_call["title"] == ["The Way of Kings"]
    assert search_call["author"] == ["Brandon Sanderson"] and search_call["cat"] == ["7020"]
    assert search_call["limit"] == ["50"] and search_call["extended"] == ["1"]
    assert transport.requests[0][1].startswith("https://indexer.example/api?")


def test_a_free_query_is_used_when_the_indexer_has_no_book_search_or_there_is_no_author(session):
    indexer = add(session)
    plain = Transport(ok("caps_plain.xml"), ok("search_newznab.xml"))

    indexers.search_one(session, indexer, MediaKind.AUDIOBOOK, "The Way of Kings", "Brandon Sanderson", now=NOW,
                        transport=plain, pacer=NoWait())
    query = parse_qs(urlsplit(plain.requests[1][1]).query)
    assert query["t"] == ["search"] and query["q"] == ["The Way of Kings Brandon Sanderson"]
    assert query["cat"] == ["3030"]

    book = Transport(ok("caps_book.xml"), ok("search_newznab.xml"))
    indexers.search_one(session, indexer, MediaKind.BOOK, "The Way of Kings", None, now=NOW, transport=book,
                        pacer=NoWait())
    assert parse_qs(urlsplit(book.requests[1][1]).query)["t"] == ["search"]


def test_search_all_asks_the_lowest_priority_first_and_skips_what_is_off_or_not_for_this_search(session):
    first = add(session, name="First", priority=5, url="https://one.example/api")
    add(session, name="Second", priority=30, url="https://two.example/api")
    off = add(session, name="Off", url="https://three.example/api")
    connections.set_indexer_enabled(session, ADMIN, off.id, False)
    manual = add(session, name="Manual only", url="https://four.example/api", automatic=False)
    transport = Routed()

    answers = indexers.search_all(session, MediaKind.BOOK, "Dune", "Frank Herbert", now=NOW, transport=transport,
                                  pacer=NoWait())

    assert [(item.name, found.skipped) for item, found in answers] == [
        ("First", None), ("Manual only", "not used for this kind of search"), ("Off", "off"), ("Second", None)]
    assert first.state == "active"
    interactive = indexers.search_all(session, MediaKind.BOOK, "Dune", None, now=NOW, interactive=True,
                                      transport=transport, pacer=NoWait())
    assert dict((item.name, found.skipped) for item, found in interactive)["Manual only"] is None
    assert manual.interactive


# --- failure: backoff, switching off, recovery -----------------------------------------------------------------------


def test_a_failure_pauses_the_indexer_with_the_next_backoff_step_and_it_returns_by_itself(session):
    indexer = add(session)
    broken = Transport(Unreachable("it did not answer in time"))
    steps = []
    moment = NOW
    for _ in range(6):
        done = indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=moment, transport=broken,
                                   pacer=NoWait())
        assert done.skipped == "failed" and done.error == "it did not answer in time"
        steps.append((indexer.state, indexer.next_try - moment))
        moment = indexer.next_try  # the time it is allowed back
    assert [wait for _, wait in steps] == [timedelta(minutes=15), timedelta(hours=1), timedelta(hours=6),
                                           timedelta(hours=24), timedelta(hours=24), timedelta(hours=24)]
    assert {state for state, _ in steps} == {"paused"}
    assert indexer.reason_code == "connection_paused" and "paused for 1 day" in indexers.reasons.sentence(
        indexer.reason_code, indexer.reason_details)

    # Paused: not asked before next_try, asked again at it, and a good answer resets everything.
    skipped = indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=indexer.next_try - timedelta(
        seconds=1), transport=broken, pacer=NoWait())
    assert skipped.skipped == "paused" and len(broken.requests) == 6
    good = Transport(ok("caps_book.xml"), ok("search_newznab.xml"))
    done = indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=indexer.next_try, transport=good,
                               pacer=NoWait())
    assert len(done.candidates) == 2
    assert (indexer.state, indexer.backoff_step, indexer.next_try, indexer.reason_code) == ("active", 0, None, None)
    indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=NOW, transport=broken, pacer=NoWait())
    assert indexer.next_try - NOW == timedelta(minutes=15)  # the backoff started over


@pytest.mark.parametrize("answer, code", [
    (ok("error_100.xml"), "connection_off_authentication_failed"),
    (ok("error_101.xml"), "connection_off_suspended"),
    (Response(401, b""), "connection_off_authentication_failed"),
    (Response(403, b""), "connection_off_authentication_failed"),
])
def test_refused_credentials_or_a_suspended_account_switch_it_off_for_a_person(session, answer, code):
    indexer = add(session)

    done = indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=NOW, transport=Transport(answer),
                               pacer=NoWait())

    assert done.skipped == "failed" and (indexer.state, indexer.reason_code, indexer.next_try) == ("off", code, None)
    again = indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=NOW + timedelta(days=9),
                                transport=Transport(answer), pacer=NoWait())
    assert again.skipped == "off"  # it does not come back by itself
    assert connections.set_indexer_enabled(session, ADMIN, indexer.id, True).state == "untested"


@pytest.mark.parametrize("answer", [Response(429, b""), Response(503, b""), Response(404, b""),
                                    Response(200, b"<html>maintenance</html>"), ok("error_500.xml")])
def test_a_busy_broken_or_confused_indexer_is_paused_not_switched_off(session, answer):
    indexer = add(session)

    indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=NOW, transport=Transport(answer),
                        pacer=NoWait())

    assert indexer.state == "paused" and indexer.next_try == NOW + timedelta(minutes=15)


def test_no_message_shown_or_recorded_holds_the_key(session):
    indexer = add(session)

    done = indexers.search_one(session, indexer, MediaKind.BOOK, "Dune", None, now=NOW,
                               transport=Transport(Unreachable("it could not be reached")), pacer=NoWait())

    shown = repr((done, indexer.reason_code, indexer.reason_details, indexer.state))
    assert KEY not in shown
    assert KEY not in repr(connections.page(session)["why"](indexer))


# --- the connection test ----------------------------------------------------------------------------------------------


def test_saving_an_indexer_runs_the_test_and_a_failing_one_is_saved_off_with_what_it_said(session):
    indexers.register()
    bad = Transport(ok("error_100.xml"))
    original = indexers.test_indexer
    try:
        connections.register_tester("indexer", lambda s, item: original(s, item, transport=bad, pacer=NoWait()))
        refused = add(session, name="Bad key")
        assert (refused.state, refused.reason_code) == ("off", "connection_off_authentication_failed")

        down = Transport(Unreachable("it could not be reached (ConnectionRefusedError)"))
        connections.register_tester("indexer", lambda s, item: original(s, item, transport=down, pacer=NoWait()))
        broken = add(session, name="Down", url="https://down.example/api")
        assert broken.state == "off" and broken.reason_code == "connection_off_failed_test_on_save"
        assert "ConnectionRefusedError" in indexers.reasons.sentence(broken.reason_code, broken.reason_details)

        good = Transport(ok("caps_plain.xml"))
        connections.register_tester("indexer", lambda s, item: original(s, item, transport=good, pacer=NoWait()))
        fine = add(session, name="Fine", url="https://fine.example/api")
        assert (fine.state, fine.reason_code) == ("active", None)
        result = indexers.test_indexer(session, fine, transport=good, pacer=NoWait())
        assert result.ok and any("does not advertise a book search" in note for note in result.warnings)
    finally:
        connections.TESTERS.pop("indexer", None)


# --- Prowlarr --------------------------------------------------------------------------------------------------------


def configure_prowlarr(session):
    settings.change(session, ADMIN, {"prowlarr_url": "http://prowlarr.local:9696/", "prowlarr_api_key": PROWLARR_KEY})


def listing(*entries) -> Response:
    return Response(200, json.dumps(list(entries)).encode())


def test_prowlarr_is_read_with_its_key_in_a_header_and_each_indexer_uses_its_own_endpoint(session):
    configure_prowlarr(session)
    transport = Transport(ok("prowlarr_indexers.json"))

    done = indexers.refresh_from_prowlarr(session, now=NOW, transport=transport)

    assert (done.added, done.updated, done.gone, done.error) == (2, 0, 0, None)  # one is off, one is odd: not added
    method, url, headers = transport.requests[0]
    assert (method, url, headers["X-Api-Key"]) == ("GET", "http://prowlarr.local:9696/api/v1/indexer", PROWLARR_KEY)
    usenet, torrent = connections.indexers(session)[1], connections.indexers(session)[0]
    assert (torrent.name, torrent.priority, torrent.protocol) == ("Example Tracker", 10, "torrent")
    assert (usenet.name, usenet.url, usenet.source, usenet.prowlarr_id) == (
        "Example Usenet", "http://prowlarr.local:9696/1", "prowlarr", 1)
    assert usenet.api_key is None and indexers.endpoint(usenet) == "http://prowlarr.local:9696/1/api"
    assert usenet.state == "untested" and usenet.categories == {"book": [7020], "audiobook": [3030]}

    # An indexer from Prowlarr is searched through its own endpoint with Prowlarr's key.
    search = Routed()
    indexers.search_one(session, usenet, MediaKind.BOOK, "Dune", None, now=NOW, transport=search, pacer=NoWait())
    assert search.requests[0].startswith("http://prowlarr.local:9696/1/api?")
    assert parse_qs(urlsplit(search.requests[0]).query)["apikey"] == [PROWLARR_KEY]
    assert PROWLARR_KEY not in repr([(i.name, i.api_key, i.reason_details) for i in connections.indexers(session)])


def test_an_indexer_prowlarr_stops_listing_is_switched_off_marked_and_comes_back_when_it_returns(session):
    configure_prowlarr(session)
    indexers.refresh_from_prowlarr(session, now=NOW, transport=Transport(ok("prowlarr_indexers.json")))
    only_tracker = listing({"id": 2, "name": "Example Tracker", "protocol": "torrent", "enable": True,
                            "priority": 10})

    done = indexers.refresh_from_prowlarr(session, now=NOW + timedelta(days=1), transport=Transport(only_tracker))

    assert (done.added, done.gone) == (0, 1)
    gone = next(item for item in connections.indexers(session) if item.prowlarr_id == 1)
    assert (gone.gone_from_prowlarr, gone.state, gone.reason_code) == (True, "off", "connection_off_gone_from_prowlarr")
    assert "no longer lists it" in indexers.reasons.sentence(gone.reason_code, gone.reason_details)
    assert session.get(Indexer, gone.id) is not None  # never deleted
    again = indexers.refresh_from_prowlarr(session, now=NOW + timedelta(days=2),
                                           transport=Transport(ok("prowlarr_indexers.json")))
    assert again.added == 0 and again.updated == 1
    assert (gone.gone_from_prowlarr, gone.state, gone.reason_code) == (False, "untested", None)


def test_a_prowlarr_that_cannot_be_read_changes_no_indexer_and_says_why(session):
    configure_prowlarr(session)
    indexers.refresh_from_prowlarr(session, now=NOW, transport=Transport(ok("prowlarr_indexers.json")))
    before = [(item.name, item.state, item.gone_from_prowlarr) for item in connections.indexers(session)]

    for answer, said in ((Unreachable("it could not be reached"), "could not be reached"),
                         (Response(401, b""), "refused the API key"),
                         (Response(500, b""), "HTTP 500"),
                         (Response(200, b"<html>"), "not JSON"),
                         (Response(200, b'{"not": "a list"}'), "list the library cannot read")):
        done = indexers.refresh_from_prowlarr(session, now=NOW, transport=Transport(answer))
        assert said in (done.error or "") and (done.added, done.gone) == (0, 0)
    assert [(item.name, item.state, item.gone_from_prowlarr) for item in connections.indexers(session)] == before


def test_prowlarr_that_is_not_set_up_is_not_read(session):
    transport = Transport(ok("prowlarr_indexers.json"))

    assert indexers.refresh_from_prowlarr(session, now=NOW, transport=transport).skipped is True
    assert transport.requests == [] and indexers.refresh_due(session, NOW) is False


def test_the_daily_read_is_recorded_is_due_once_a_day_and_waits_after_a_failure(ready_app, session):
    configure_prowlarr(session)
    session.commit()
    assert indexers.refresh_due(session, NOW) is True

    done = indexers.read_prowlarr(session, now=NOW, transport=Transport(ok("prowlarr_indexers.json")))
    session.commit()

    assert done.added == 2
    assert indexers.refresh_due(session, NOW + timedelta(hours=23)) is False
    assert indexers.refresh_due(session, NOW + timedelta(hours=24)) is True
    reads = session.scalars(select(Activity).where(Activity.kind == ActivityKind.PROWLARR_READ.value)).all()
    assert [(item.outcome, item.through) for item in reads] == [("succeeded", "background")]
    failed = indexers.read_prowlarr(session, now=NOW + timedelta(days=3), transport=Transport(Response(500, b"")))
    assert failed.error and len(session.scalars(select(Activity).where(
        Activity.kind == ActivityKind.PROWLARR_READ.value)).all()) == 1  # a failed read is not recorded
    assert PROWLARR_KEY not in repr([entity.attributes for item in reads for entity in item.generated])


def test_the_worker_reads_prowlarr_once_a_day_and_retries_a_failed_read_after_an_hour(ready_app, monkeypatch):
    session = get_session_factory(ready_app)()
    with ready_app.app_context():
        configure_prowlarr(session)
        session.commit()
    answers = [Unreachable("it could not be reached"), ok("prowlarr_indexers.json")]
    seen = []

    def transport(method, url, headers, body):
        seen.append(url)
        answer = answers.pop(0) if answers else ok("prowlarr_indexers.json")
        if isinstance(answer, Exception):
            raise answer
        return answer

    real = indexers.read_prowlarr
    monkeypatch.setattr(indexers, "read_prowlarr", lambda s, *a, **k: real(s, *a, transport=transport, **k))
    watcher = dropfolder.Watcher()
    first = workers.tick(ready_app, watcher, 0, wall=NOW)
    soon = workers.tick(ready_app, watcher, 31, wall=NOW + timedelta(minutes=30))
    later = workers.tick(ready_app, watcher, 62, wall=NOW + timedelta(hours=1, minutes=1))
    again = workers.tick(ready_app, watcher, 93, wall=NOW + timedelta(hours=2))
    next_day = workers.tick(ready_app, watcher, 124, wall=NOW + timedelta(hours=26))

    assert (first["prowlarr"], soon["prowlarr"], later["prowlarr"], again["prowlarr"], next_day["prowlarr"]) == (
        0, 0, 1, 0, 1)
    assert len(seen) == 3
    session.close()


# --- the real transport, against a server of its own -----------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "http://elsewhere.invalid/")
            self.end_headers()
        elif self.path.startswith("/missing"):
            self.send_response(404)
            self.end_headers()
        else:
            body = fixture("caps_book.xml")
            _Handler.last_agent = self.headers.get("User-Agent")  # before the answer: the client reads at once
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args):  # silence
        pass


@pytest.fixture
def server():
    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    thread.join(timeout=5)


def test_the_real_transport_reads_an_answer_says_who_asks_and_does_not_follow_a_redirect(server):
    answer = http.fetch("GET", f"{server}/api?t=caps", {}, None)

    assert answer.status == 200 and indexers.parse_caps(answer.body).book_search is True
    assert _Handler.last_agent.startswith("LibraryAssembler/")
    assert http.fetch("GET", f"{server}/missing", {}, None).status == 404
    with pytest.raises(Unreachable, match="redirects"):
        http.fetch("GET", f"{server}/redirect", {}, None)
    with pytest.raises(Unreachable) as caught:
        http.fetch("GET", "http://127.0.0.1:9/api?apikey=" + KEY, {}, None)
    assert KEY not in str(caught.value) and "127.0.0.1" not in str(caught.value)


def test_an_address_is_under_its_base_only_when_it_really_is(server):
    assert http.under("https://a.example/api", "https://a.example/api?t=caps")
    assert http.under("https://a.example", "https://a.example/x")
    assert not http.under("https://a.example", "https://a.example.evil.example/x")
    assert not http.under("https://a.example/api", "https://a.example/apix")
