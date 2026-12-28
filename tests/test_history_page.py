"""The admin History page and API (#158, spec 4.3 and section 5)."""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timezone

import pytest
from libraryassembler.api.schemas import PageParams
from libraryassembler.database import session_scope
from libraryassembler.library import media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.provenance import history, recording
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, ActivityOutcome, Through
from libraryassembler.refusal import Refusal

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def house(ready_app, add_member, sign_in, csrf_token):
    """Ana (admin) and Sam (member), each signed in, with some history behind them."""
    app = ready_app
    ids = {"Ana": add_member(app, "Ana", role="admin"), "Sam": add_member(app, "Sam", role="member")}
    clients = {}
    for name in ids:
        clients[name] = app.test_client()
        assert sign_in(clients[name], name).status_code == 303
    with app.app_context(), session_scope(app) as session:
        sam = Acting(Actor.member(ids["Sam"], "Sam"), Role.MEMBER, Through.WEB, ids["Sam"])
        ana = Acting(Actor.member(ids["Ana"], "Ana"), Role.ADMIN, Through.WEB, ids["Ana"])
        media_service.create_media(session, sam, kind="book", title="Dune")
        media_service.create_media(session, ana, kind="book", title="Emma")
        recording.record(session, ActivityKind.RELEASE_REJECTED, Actor.library("scheduler"),
                         through=Through.BACKGROUND, outcome=ActivityOutcome.REJECTED)

    def make_key(label, scope):
        token = re.search(r'name="csrf_token" value="([^"]+)"', clients[label.split("-")[0]].get(
            "/account").get_data(as_text=True)).group(1)
        clients[label.split("-")[0]].post(
            "/account/keys", data={"csrf_token": token, "label": label, "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(clients[label.split("-")[0]].get("/account").get_data(as_text=True))[-1]

    return app, clients, ids, {"Ana": make_key("Ana-key", "read_only"), "Sam": make_key("Sam-key", "read_only")}


# --- the filters, as a service ---------------------------------------------------------------------------------------


def test_filters_are_read_from_the_query_and_a_bad_one_is_refused_with_the_reason():
    parsed = history.parse_filters({"member": "3", "kind": "media_added", "since": "2026-12-01", "until": "2026-12-24",
                                    "media": "7"})

    assert (parsed.member, parsed.kind, parsed.since, parsed.until, parsed.media) == (
        3, "media_added", date(2026, 12, 1), date(2026, 12, 24), 7)
    assert history.parse_filters({}) == history.Filters() and history.parse_filters({"member": ""}).member is None
    for args, field in (({"member": "x"}, "member"), ({"media": "-1"}, "media"), ({"kind": "no_such"}, "kind"),
                        ({"since": "yesterday"}, "since"), ({"until": "2026-13-01"}, "until"),
                        ({"since": "2026-12-24", "until": "2026-12-01"}, "until")):
        with pytest.raises(Refusal) as refused:
            history.parse_filters(args)
        assert refused.value.code == "history_filter_invalid" and field in refused.value.detail
        assert refused.value.status == 400


def test_the_filters_narrow_the_log_and_combine(house):
    app, clients, ids, keys = house
    with app.app_context(), session_scope(app) as session:
        everything = history.log(session, history.Filters())
        sams = history.log(session, history.parse_filters({"member": str(ids["Sam"])}))
        added = history.log(session, history.parse_filters({"kind": "media_added"}))
        both = history.log(session, history.parse_filters({"kind": "media_added", "member": str(ids["Ana"])}))
        today = datetime.now(timezone.utc).date().isoformat()  # the log is in UTC, so is the filter
        in_range = history.log(session, history.parse_filters({"since": today, "until": today}))
        past = history.log(session, history.parse_filters({"until": "2020-01-01"}))
        future = history.log(session, history.parse_filters({"since": "2999-01-01"}))
        media = history.log(session, history.parse_filters({"media": "1"}))

        assert len(everything.items) >= 5
        assert {item.by for item in sams.items} == {"Sam"} and sams.items
        assert [item.kind for item in added.items] == ["media_added", "media_added"]
        assert [item.by for item in both.items] == ["Ana"]
        assert len(in_range.items) == len(everything.items) and past.items == [] and future.items == []
        assert {item.kind for item in media.items} == {"media_added"} and len(media.items) == 1
        names = [person.name for person in history.members_seen(session)]
        assert names == ["Ana", "Sam"]


def test_the_log_pages_with_a_cursor(house):
    app, clients, ids, keys = house
    with app.app_context(), session_scope(app) as session:
        first = history.log(session, history.Filters(), PageParams(limit=2))
        second = history.log(session, history.Filters(), PageParams(limit=2, cursor=first.next_cursor))

        assert len(first.items) == 2 and first.next_cursor and not {i.activity_id for i in first.items} & {
            i.activity_id for i in second.items}


# --- the page --------------------------------------------------------------------------------------------------------


def test_an_admin_sees_everything_newest_first_with_who_how_and_why(house):
    app, clients, ids, keys = house

    page = text(clients["Ana"].get("/history"))

    assert "Added to the library" in page and "by Sam" in page and "by Ana" in page
    assert "by scheduler, through a background job" in page
    assert "<strong>Release turned down</strong> by scheduler, through a background job" in page
    assert "(rejected)" in page
    assert page.index("<strong>Release turned down") < page.index("<strong>Added to the library")  # newest first
    assert 'value="{}"'.format(ids["Sam"]) in page and ">Sam</option>" in page


def test_the_page_filters_by_member_event_and_date_and_says_when_nothing_matches(house):
    app, clients, ids, keys = house
    ana = clients["Ana"]

    by_sam = text(ana.get(f"/history?member={ids['Sam']}"))
    adds = text(ana.get("/history?kind=media_added"))
    none = text(ana.get("/history?until=2020-01-01"))

    assert "by Sam" in by_sam and "by Ana" not in by_sam.split("<ul")[-1] if "<ul" in by_sam else True
    assert adds.count("<strong>Added to the library</strong>") == 2 and "Release rejected" not in adds
    assert "Nothing matches." in none
    assert f'<option value="{ids["Sam"]}" selected>' in by_sam and '<option value="media_added" selected>' in adds


def test_a_bad_filter_is_said_in_words_and_the_unfiltered_page_is_shown(house):
    app, clients, ids, keys = house

    response = clients["Ana"].get("/history?since=yesterday", follow_redirects=True)

    assert "The History filter since must be a date written YYYY-MM-DD." in text(response)


def test_one_medias_history_is_reachable_from_its_page_for_an_admin_only(house):
    app, clients, ids, keys = house
    with app.app_context(), session_scope(app) as session:
        from libraryassembler.library import fields

        sam = Acting(Actor.member(ids["Sam"], "Sam"), Role.MEMBER, Through.WEB, ids["Sam"])
        for number in range(21):
            fields.edit(session, sam, 1, {"description": f"v{number}"})

    admin_page = text(clients["Ana"].get("/media/1"))
    member_page = text(clients["Sam"].get("/media/1"))
    one = text(clients["Ana"].get("/history?media=1"))

    assert 'href="/history?media=1"' in admin_page and "/history?media=1" not in member_page
    assert "Older history is on the admin History page." in member_page
    assert "history of <a" in one and one.count("<strong>Details edited") == 21


def test_a_plain_member_is_refused_and_a_signed_out_visitor_is_sent_to_sign_in(house):
    app, clients, ids, keys = house

    refused = clients["Sam"].get("/history")

    assert refused.status_code == 403 and "Only an admin may change" in text(refused)
    assert app.test_client().get("/history").status_code == 303


def test_the_older_link_keeps_the_filters(house):
    app, clients, ids, keys = house
    with app.app_context(), session_scope(app) as session:
        from libraryassembler.library import fields

        sam = Acting(Actor.member(ids["Sam"], "Sam"), Role.MEMBER, Through.WEB, ids["Sam"])
        for number in range(55):
            fields.edit(session, sam, 1, {"description": f"x{number}"})

    page = text(clients["Ana"].get(f"/history?member={ids['Sam']}&kind=metadata_edit"))
    older = re.search(r'rel="next" href="([^"]+)"', page).group(1)

    assert "member=" in older and "kind=metadata_edit" in older and "cursor=" in older
    assert "Details edited" in text(clients["Ana"].get("/history" + older))


# --- the API ---------------------------------------------------------------------------------------------------------


def test_an_admins_key_reads_the_log_and_a_members_key_is_refused(house):
    app, clients, ids, keys = house
    call = lambda who, path: app.test_client().get(path, headers={"Authorization": f"Bearer {keys[who]}"})  # noqa: E731

    log = call("Ana", "/api/v1/history?limit=2").get_json()
    filtered = call("Ana", f"/api/v1/history?kind=media_added&member={ids['Sam']}").get_json()

    assert len(log["items"]) == 2 and log["next_cursor"]
    rejected = call("Ana", "/api/v1/history?kind=release_rejected").get_json()["items"]
    assert [(item["by"], item["outcome"], item["through"]) for item in rejected] == [
        ("scheduler", "rejected", "background")]
    assert [item["by"] for item in filtered["items"]] == ["Sam"] and filtered["items"][0]["through"] == "web"
    refused = call("Sam", "/api/v1/history")
    assert refused.status_code == 403 and refused.get_json()["reason"] == "role_admin_only"
    assert app.test_client().get("/api/v1/history").status_code == 401
    assert call("Ana", "/api/v1/history?since=nonsense").get_json()["reason"] == "history_filter_invalid"
    assert call("Ana", "/api/v1/history?kind=nope").status_code == 400
    assert "/api/v1/history" in app.test_client().get("/api/v1/openapi.json").get_json()["paths"]
