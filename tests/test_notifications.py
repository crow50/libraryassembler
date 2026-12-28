"""Notifications (slice 12, spec 4.13): targets that are tested on save, a queue sent by the worker with its retries and
its give-up after a day, what the watchers tell about (one message per arrival, a change of connection, a stuck search,
a follow's suggestions), a baseline that never replays history, and an address that is never shown or recorded."""
# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
from __future__ import annotations

import html
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from libraryassembler.follows.models import EntryState, Follow, FollowEntry
from libraryassembler.library import media as media_service
from libraryassembler.notifications import sender, service, watch
from libraryassembler.notifications.events import Event
from libraryassembler.notifications.models import Delivery, Message, Seen
from libraryassembler.provenance import Entity
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval import connections
from libraryassembler.retrieval.health import connections_of, problems
from libraryassembler.retrieval.models import SearchStatus
from sqlalchemy import select

from test_connections import house  # noqa: F401  (fixture)
from test_placement import ADMIN, SAM
from test_placement import arrive
from test_identification import epub
from test_recycle import library  # noqa: F401  (fixture)

ADDRESS = "json://notify.example/hook?token=tok-abc123"
T0 = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)


class Wire:
    """A stand-in for Apprise: records what it was asked to send and fails when told to."""

    def __init__(self):
        self.sent, self.fail = [], None

    def __call__(self, address, title, body):
        if self.fail:
            return self.fail
        self.sent.append((address, title, body))
        return None


@pytest.fixture
def wire():
    fake = Wire()
    sender.use(fake)
    yield fake
    sender.use(None)


def make(session, name="Phone", events=None, address=ADDRESS):
    made = service.add_target(session, ADMIN, name=name, address=address, events=events)
    session.flush()
    return made


# --- targets ---------------------------------------------------------------------------------------------------------


def test_a_target_is_tested_when_it_is_saved_and_kept_off_when_the_test_fails(library, wire):
    app, session, _ = library
    with app.app_context():
        good = make(session)
        assert (good.state, good.enabled) == ("active", True) and wire.sent[0][1].startswith("LibraryAssembler")
        wire.fail = "The service did not accept the message."
        bad = make(session, "Chat", address="tgram://bot/chat")
        assert (bad.state, bad.enabled, bad.reason_code) == ("off", False, "connection_off_failed_test_on_save")
        assert "switched off because its test failed" in service.why(bad)
        assert [item.ok for item in service.health(session)] == [False, True]  # Chat, Phone


def test_an_address_is_never_recorded_in_history_or_shown_in_a_reason(library, wire):
    app, session, _ = library
    with app.app_context():
        wire.fail = "The service did not accept the message."
        target = make(session)
        shown = [json.dumps(row.attributes) for row in session.scalars(select(Entity))]
        assert not any("tok-abc123" in text or "notify.example" in text for text in shown)
        assert "tok-abc123" not in json.dumps(target.reason_details) and "tok-abc123" not in service.why(target)
        assert any('"address_changed": true' in text for text in shown)


def test_a_bad_address_a_duplicate_name_and_a_member_are_refused(library, wire):
    app, session, _ = library
    with app.app_context():
        make(session)
        with pytest.raises(Refusal) as shape:
            service.add_target(session, ADMIN, name="X", address="not an address")
        assert "Apprise address" in shape.value.detail
        with pytest.raises(Refusal) as twice:
            service.add_target(session, ADMIN, name="Phone", address=ADDRESS)
        assert twice.value.code == "connection_name_taken"
        with pytest.raises(Refusal) as unknown:
            service.add_target(session, ADMIN, name="Y", address=ADDRESS, events=["nonsense"])
        assert "nonsense" in unknown.value.detail
        with pytest.raises(Refusal):
            service.add_target(session, SAM, name="Z", address=ADDRESS)


def test_a_blank_address_keeps_the_old_one_and_a_new_one_is_tested_again(library, wire):
    app, session, _ = library
    with app.app_context():
        target = make(session)
        wire.sent.clear()
        service.edit_target(session, ADMIN, target.id, name="Phone 2", address="", events=["review_needed"])
        assert (target.name, target.events, target.address, wire.sent) == ("Phone 2", ["review_needed"], ADDRESS, [])
        service.edit_target(session, ADMIN, target.id, address="json://other.example/x")
        assert target.address == "json://other.example/x" and len(wire.sent) == 1


def test_a_failed_target_is_switched_on_again_by_a_test_that_passes(library, wire):
    app, session, _ = library
    with app.app_context():
        wire.fail = "No."
        target = make(session)
        assert target.state == "off"
        wire.fail = None
        done, passed = service.test_target(session, ADMIN, target.id)
        assert passed and (done.state, done.enabled, done.reason_code) == ("active", True, None)


# --- the queue -------------------------------------------------------------------------------------------------------


def test_a_message_is_queued_only_for_a_working_target_that_wants_the_event_and_carries_a_link(library, wire):
    app, session, _ = library
    with app.app_context():
        app.config["BASE_URL"] = "https://lib.example/"
        make(session, "Phone", ["review_needed"])
        make(session, "Chat", ["copy_organized"])
        wire.fail = "Down."
        make(session, "Dead", ["review_needed"])  # off after its failing test
        wire.fail = None
        assert service.enqueue(session, Event.REVIEW_NEEDED, "One to look at", "A thing.", "/activity", now=T0) == 1
        message = session.scalar(select(Message))
        assert message.link == "https://lib.example/activity" and service.queued(session, message.target_id) == 1


def test_without_a_base_url_a_message_has_no_link(library, wire):
    app, session, _ = library
    with app.app_context():
        app.config["BASE_URL"] = ""
        make(session)
        service.enqueue(session, Event.REVIEW_NEEDED, "T", "B", "/activity", now=T0)
        assert session.scalar(select(Message)).link is None and not service.links_work()


def test_a_message_goes_once_and_a_failure_is_retried_after_1_5_15_60_and_360_minutes_then_dropped_after_a_day(
        library, wire):
    app, session, _ = library
    with app.app_context():
        target = make(session)
        wire.sent.clear()
        service.enqueue(session, Event.REVIEW_NEEDED, "T", "B", None, now=T0)
        message = session.scalar(select(Message))
        wire.fail = "Down."
        when = T0
        for minutes in (1, 5, 15, 60, 360, 360):
            assert service.deliver_due(session, when) == 0
            assert message.next_attempt_at == when + timedelta(minutes=minutes), minutes
            assert service.deliver_due(session, when + timedelta(minutes=minutes) - timedelta(seconds=1)) == 0
            when = message.next_attempt_at
        assert message.state == "queued" and not target.unhealthy
        service.deliver_due(session, T0 + timedelta(hours=24))
        assert (message.state, target.unhealthy) == ("dropped", True)
        health = service.health(session)[0]
        assert (health.ok, health.state) == (False, "dropping messages")
        assert problems(session) >= 1 and any(item.kind == "notification" for item in connections_of(session))
        service.enqueue(session, Event.REVIEW_NEEDED, "T2", "B2", None, now=T0 + timedelta(hours=25))
        wire.fail = None
        assert service.deliver_due(session, T0 + timedelta(hours=25)) == 1
        assert target.unhealthy is False and service.health(session)[0].ok
        outcomes = [row.outcome for row in session.scalars(select(Delivery).order_by(Delivery.id))]
        assert outcomes.count("dropped") == 1 and outcomes[-1] == "sent" and "failed" in outcomes


def test_a_message_for_a_target_switched_off_is_dropped_not_sent(library, wire):
    app, session, _ = library
    with app.app_context():
        target = make(session)
        service.enqueue(session, Event.REVIEW_NEEDED, "T", "B", None, now=T0)
        wire.sent.clear()
        service.set_enabled(session, ADMIN, target.id, False)
        assert service.deliver_due(session, T0) == 0 and wire.sent == []
        assert session.scalar(select(Message)).state == "dropped" and not target.unhealthy


def test_the_log_and_old_messages_are_forgotten_after_30_days(library, wire):
    app, session, _ = library
    with app.app_context():
        target = make(session)
        service.enqueue(session, Event.REVIEW_NEEDED, "T", "B", None, now=T0)
        service.deliver_due(session, T0)
        later = datetime.now(timezone.utc) + timedelta(days=31)  # the test message was logged at the real time
        assert session.scalar(select(Delivery).where(Delivery.target_id == target.id)) is not None
        service.purge(session, later)
        assert session.scalar(select(Delivery)) is None and session.scalar(select(Message)) is None


def test_removing_a_target_removes_its_messages_and_log(library, wire):
    app, session, _ = library
    with app.app_context():
        target = make(session)
        service.enqueue(session, Event.REVIEW_NEEDED, "T", "B", None, now=T0)
        service.remove_target(session, ADMIN, target.id)
        assert session.scalar(select(Message)) is None and session.scalar(select(Delivery)) is None


# --- the watchers ----------------------------------------------------------------------------------------------------


def test_the_first_round_only_notes_what_is_there_and_never_replays_history(library, wire):
    app, session, tmp = library
    with app.app_context():
        arrive(session, "book", {"kings.epub": epub("The Way of Kings", ("Brandon Sanderson",))})
        make(session)
        assert watch.scan(session) == 0 and session.get(Seen, "baseline") is not None
        assert watch.scan(session) == 0  # and it does not tell about it later either


def test_an_arrival_is_one_message_however_many_items_and_is_told_once(library, wire):
    app, session, tmp = library
    with app.app_context():
        make(session, events=["copy_organized", "review_needed"])
        watch.scan(session)  # the baseline
        arrive(session, "book", {"kings.epub": epub("The Way of Kings", ("Brandon Sanderson",))})
        assert watch.scan(session) == 1
        message = session.scalar(select(Message))
        assert message.event == "copy_organized" and "The Way of Kings" in message.body and message.title == \
            "Organized 1 copy"
        assert watch.scan(session) == 0


def test_a_connection_going_off_and_coming_back_is_one_message_each_and_a_short_pause_none(library, wire):
    app, session, _ = library
    with app.app_context():
        make(session, events=["connection_off", "connection_back"])
        indexer = connections.add_indexer(session, ADMIN, name="Usenet", protocol="usenet",
                                          url="https://i.example/api", api_key="k")
        indexer.state = "active"
        session.flush()
        watch.scan(session)
        indexer.state, indexer.backoff_step = "paused", 1
        assert watch.scan(session) == 0
        indexer.backoff_step = 3
        assert watch.scan(session) == 1 and watch.scan(session) == 0
        indexer.state, indexer.reason_code = "off", "connection_off_authentication_failed"
        indexer.reason_details = {"connection": "Usenet"}
        assert watch.scan(session) == 0  # still the same trouble: one message
        indexer.state, indexer.reason_code = "active", None
        assert watch.scan(session) == 1
        titles = [row.title for row in session.scalars(select(Message).order_by(Message.id))]
        assert titles == ["Usenet is off", "Usenet is back"]


def test_a_search_that_needs_attention_is_told_once_and_again_after_it_clears(library, wire):
    app, session, tmp = library
    with app.app_context():
        make(session, events=["needs_attention"])
        media = media_service.create_media(session, SAM, kind="book", title="Dune", authors=["Frank Herbert"])
        watch.scan(session)
        status = SearchStatus(media_id=media.id, updated_at=T0, backoff_step=0)
        session.add(status)
        status.attention_code = "attention_retry_cap_reached"
        status.attention_details = {"cap": 5}
        session.flush()
        assert watch.scan(session) == 1 and watch.scan(session) == 0
        assert "Dune" in session.scalar(select(Message)).title
        status.attention_code = None
        session.flush()
        assert watch.scan(session) == 0
        status.attention_code = "attention_retry_cap_reached"
        session.flush()
        assert watch.scan(session) == 1


def test_a_follows_new_suggestions_are_one_message_for_the_batch(library, wire):
    app, session, _ = library
    with app.app_context():
        make(session, events=["follow_suggestion"])
        watch.scan(session)
        follow = Follow(target="author", provider_key="OL1A", name="Ada Quill", formats=["book"], mode="suggest",
                        state="active", created_by="Sam", created_at=T0)
        session.add(follow)
        session.flush()
        for number in (1, 2, 3):
            session.add(FollowEntry(follow_id=follow.id, work=f"openlibrary:OL{number}W", title=f"Book {number}",
                                    identity=f"book{number}", record={}, origin="new",
                                    state=EntryState.SUGGESTED.value, updated_at=T0))
        session.flush()
        assert watch.scan(session) == 1
        message = session.scalar(select(Message))
        assert message.title == "3 suggestions from Ada Quill" and "and 1 more" in message.body
        assert watch.scan(session) == 0


# --- the page, and a real Apprise send -------------------------------------------------------------------------------


def text(response):
    return html.unescape(response.get_data(as_text=True))


def post(browser, token, path, **data):
    response = browser.post(path, data={"csrf_token": token(browser, "/settings/notifications"), **data})
    assert response.status_code == 303, response.get_data(as_text=True)[:300]
    return text(browser.get(response.headers["Location"]))


def test_the_page_adds_tests_switches_and_removes_a_target_and_never_shows_the_address(house, wire):
    app, browsers, token = house
    ana = browsers["Ana"]
    assert "No target yet" in text(ana.get("/settings/notifications"))
    said = post(ana, token, "/settings/notifications", name="Phone", address=ADDRESS, events=["review_needed"])
    assert "Added “Phone”." in said and "The test message was sent." in said
    page = text(ana.get("/settings/notifications"))
    assert "tok-abc123" not in page and "notify.example" not in page and "messages will carry no links" in page
    assert "test" in page and "working" in page
    assert "Send a test" in page and "Delivery log" in page
    assert "The test message to “Phone” was sent." in post(ana, token, "/settings/notifications/1/test")
    wire.fail = "No."
    assert "failed" in post(ana, token, "/settings/notifications/1/test")
    assert "is switched off." in post(ana, token, "/settings/notifications/1/enabled", enabled="0")
    assert "Phone" in text(ana.get("/settings/health"))
    assert "Removed." in post(ana, token, "/settings/notifications/1/remove")
    assert browsers["Sam"].get("/settings/notifications").status_code == 403


def test_apprise_itself_posts_a_json_message_to_a_web_address():
    received = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Hook)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        problem = sender.apprise_sender(f"json://127.0.0.1:{server.server_port}/hook", "A title", "A body.")
    finally:
        server.shutdown()
    assert problem is None
    assert received[0]["title"] == "A title" and received[0]["message"] == "A body."
    assert sender.apprise_sender("json://127.0.0.1:1/hook", "T", "B") is not None
    assert "understand" in sender.apprise_sender("bogus://x", "T", "B")
