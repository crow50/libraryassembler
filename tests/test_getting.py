"""The pages for getting media: the Wanted states, "Get it", interactive search, a forced pick, the blocklist, cancel
and the Activity grab list (#204, spec 4.7 and section 5). Any member may do all of it; the indexers answer from a
scripted feed and the client is the fake.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Media
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval import connections, grabs, indexers, judge, wanted
from libraryassembler.retrieval.fake import FakeClient
from libraryassembler.retrieval.models import BlocklistEntry, Grab, SearchStatus
from sqlalchemy import select

from test_grabs import NAME, Indexer, NoWait, item, rss
from test_placement import KINGS, SANDERSON
from test_recycle import house, library  # noqa: F401  (fixtures: the household, signed in)

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
MOBI = "Brandon Sanderson - The Way of Kings [mobi]"


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def home(house, monkeypatch, add_member, sign_in):  # noqa: F811
    """The household, a book wanted, an indexer and a client set up, the feed and the client scripted."""
    app, clients, tmp, writer, reader = house
    monkeypatch.setattr(connections, "TESTERS", {})
    fake = FakeClient()
    grabs.set_adapter_factory(lambda client: fake)
    feed = Indexer(**{"usenet.example": rss(item(NAME, "u1"), item(MOBI, "u2"),
                                            item("Brandon Sanderson - Words of Radiance [epub]", "u3"))})
    real = indexers.search_all
    monkeypatch.setattr(wanted.indexers, "search_all",
                        lambda *a, **k: real(*a, **{"transport": feed, "pacer": NoWait(), **k}))
    monkeypatch.setattr(indexers, "PACER", NoWait())
    from libraryassembler.database import get_session_factory

    session = get_session_factory(app)()
    connections.add_indexer(session, ADMIN, name="Usenet", protocol="usenet", url="https://usenet.example/api")
    connections.add_client(session, ADMIN, name="SAB", type="sabnzbd", url="http://sab.example")
    book = media_service.create_media(session, SAM, kind="book", title=KINGS, authors=SANDERSON, wanted=True)
    session.commit()

    class Home:
        pass

    h = Home()
    h.app, h.clients, h.session, h.fake, h.feed, h.book = app, clients, session, fake, feed, book
    h.writer, h.reader = writer, reader
    yield h
    grabs.set_adapter_factory(None)
    session.close()


def post(client, csrf_token, path, referer="/wanted", **data):
    response = client.post(path, data={"csrf_token": csrf_token(client, referer), **data})
    assert response.status_code == 303, response.get_data(as_text=True)[:300]
    return text(client.get(response.headers["Location"]))


# --- Wanted states --------------------------------------------------------------------------------------------------


def test_the_wanted_page_says_where_each_one_stands_from_searching_to_downloading_and_held(home, csrf_token):
    sam = home.clients["Sam"]

    assert "searching" in text(sam.get("/wanted")) and "It will be searched in a moment" in text(sam.get("/wanted"))
    grabs.tick(home.session, NOW, transport=home.feed)
    home.session.commit()
    home.fake.progress("fake-1", 0.4)
    grabs.tick(home.session, NOW + timedelta(minutes=1), transport=home.feed)
    home.session.commit()
    page = text(sam.get("/wanted"))
    assert "Downloading 40%" in page and '<progress max="1" value="0.4"' in page
    assert "Cancel the download" in page and "Stop wanting this" in page and "Choose a release" in page


def test_a_media_waiting_on_a_setup_problem_says_so_in_the_reasons_words(home):
    home.fake.unreachable = "it could not be reached"
    grabs.tick(home.session, NOW, transport=home.feed)
    grabs.tick(home.session, NOW + timedelta(minutes=1), transport=home.feed)
    home.session.commit()

    page = text(home.clients["Sam"].get("/wanted"))

    assert "waiting" in page and "SAB cannot be reached" in page and "it could not be reached" in page


def test_a_media_that_needs_attention_and_one_with_nothing_set_up_say_why(home):
    home.session.add(SearchStatus(media_id=home.book.id, attention_code="attention_retry_cap_reached",
                                  attention_details={"cap": 5}, backoff_step=0, updated_at=NOW))
    home.session.commit()
    assert "Needs attention" in text(home.clients["Sam"].get("/wanted"))
    assert "5" in wanted.state_of(home.session, home.book).detail
    home.session.get(SearchStatus, home.book.id).attention_code = None
    for client in connections.clients(home.session):
        connections.set_client_enabled(home.session, ADMIN, client.id, False)
    home.session.commit()
    assert "Nothing can be searched yet" in text(home.clients["Sam"].get("/wanted"))


def test_the_media_page_has_a_getting_it_panel_with_its_attempts(home, csrf_token):
    sam = home.clients["Sam"]
    grabs.tick(home.session, NOW, transport=home.feed)
    home.session.commit()

    page = text(sam.get(f"/media/{home.book.id}"))

    assert "Getting it" in page and "grabbed" in page and "1 attempt" in page and NAME in page
    done = post(sam, csrf_token, f"/media/{home.book.id}/search-now", referer=f"/media/{home.book.id}")
    assert "searched again in the next half minute" in done


# --- "Get it" ---------------------------------------------------------------------------------------------------------


def get_it(client, csrf_token, **data):
    form = {"title": "Elantris", "authors": SANDERSON, "work": "openlibrary:OL1W", "isbn": "9780765350374",
            "formats": "book", "back": "/add?q=elantris", **data}
    response = client.post("/add/get", data={"csrf_token": csrf_token(client, "/add"), **form})
    assert response.status_code == 303, response.get_data(as_text=True)[:300]
    return response, text(client.get(response.headers["Location"]))


def test_get_it_makes_the_media_and_wants_it_and_a_second_time_says_it_is_already_wanted(home, csrf_token):
    sam = home.clients["Sam"]

    first_response, first = get_it(sam, csrf_token)
    _, again = get_it(sam, csrf_token)

    assert "ebook added and wanted" in first and "Elantris" in first
    assert first_response.headers["Location"].endswith("#flash") or "#" in first_response.headers["Location"]
    assert "ebook already wanted" in again
    made = home.session.scalars(select(Media).where(Media.title == "Elantris")).one()
    assert made.wanted and [i.value for i in made.identifiers] == ["9780765350374"]


def test_get_it_for_a_media_that_exists_wants_it_and_for_a_held_one_says_so(home, csrf_token):
    sam = home.clients["Sam"]
    media_service.add_identifier(home.session, SAM, home.book.id, "isbn", "9780765326355")
    home.book.wanted = False
    home.session.commit()
    data = {"title": KINGS, "authors": SANDERSON, "isbn": "9780765326355", "work": "openlibrary:OL15358691W"}

    assert "ebook wanted: the library will look" in get_it(sam, csrf_token, **data)[1]
    home.session.expire_all()
    assert home.session.get(Media, home.book.id).wanted is True
    from libraryassembler.library.models import Copy

    home.session.add(Copy(media_id=home.book.id, format="epub", state="organized", added_at=NOW))
    home.book.wanted = False
    home.session.commit()
    assert "ebook already in the library" in get_it(sam, csrf_token, **data)[1]
    home.session.expire_all()
    assert home.session.get(Media, home.book.id).wanted is False  # a held media is never re-wanted by this


# --- interactive search and picking ----------------------------------------------------------------------------------


def test_interactive_search_lists_every_candidate_best_first_with_the_reason_for_each_rejection(home):
    page = text(home.clients["Sam"].get(f"/media/{home.book.id}/releases"))

    rows = re.findall(r'<tr id="release-\d+" class="(accepted|rejected)">(.*?)</tr>', page, re.S)
    assert [kind for kind, _ in rows] == ["accepted", "accepted", "rejected"]
    assert NAME in rows[0][1] and MOBI in rows[1][1]  # epub before mobi, from the format list
    assert "accepted" in rows[0][1] and 'does not match' in rows[2][1] and "Words of Radiance" in rows[2][1]
    assert "Choose it anyway" in rows[2][1] and "Choose it anyway" not in rows[0][1]


def test_picking_an_accepted_release_hands_it_to_the_client_and_one_at_a_time(home, csrf_token):
    sam = home.clients["Sam"]
    release = judge.remember(home.session, connections.indexers(home.session)[0],
                             indexers.parse_search(rss(item(NAME, "u1")), "usenet")[0])
    home.session.commit()

    said = post(sam, csrf_token, f"/media/{home.book.id}/releases/grab", referer=f"/media/{home.book.id}/releases",
                release_id=str(release.id))
    assert "Handed to the download client" in said
    grab = home.session.scalars(select(Grab)).one()
    assert (grab.release_id, grab.state, grab.forced, grab.intent, grab.requested_by) == (
        release.id, "grabbed", False, "fill", "Sam")
    again = post(sam, csrf_token, f"/media/{home.book.id}/releases/grab", referer=f"/media/{home.book.id}/releases",
                 release_id=str(release.id))
    assert "already being fetched" in again


def test_a_rejected_release_needs_the_forced_box_and_a_forced_pick_is_recorded_as_a_persons_choice(home, csrf_token):
    sam = home.clients["Sam"]
    page = home.clients["Sam"].get(f"/media/{home.book.id}/releases")
    assert page.status_code == 200
    rejected = next(r for r in home.session.scalars(select(wanted.Release)) if "Radiance" in r.title)
    path = f"/media/{home.book.id}/releases/grab"

    refused = post(sam, csrf_token, path, referer=f"/media/{home.book.id}/releases", release_id=str(rejected.id))
    assert "does not match" in refused and home.session.scalars(select(Grab)).all() == []
    done = post(sam, csrf_token, path, referer=f"/media/{home.book.id}/releases", release_id=str(rejected.id),
                force="on")

    assert "Handed to the download client" in done
    grab = home.session.scalars(select(Grab)).one()
    assert grab.forced is True
    from libraryassembler.provenance import Activity

    forced = [a for a in home.session.scalars(select(Activity)) if a.reason_code == "manual_forced_pick"]
    assert len(forced) == 1 and "chose this release by hand" in wanted.reasons.sentence(
        forced[0].reason_code, forced[0].reason_details)


def test_picking_for_a_held_media_is_an_add_not_a_fill_and_an_unknown_release_is_refused(home, csrf_token):
    from libraryassembler.library.models import Copy

    home.session.add(Copy(media_id=home.book.id, format="epub", state="organized", added_at=NOW))
    home.session.commit()
    release = judge.remember(home.session, connections.indexers(home.session)[0],
                             indexers.parse_search(rss(item(NAME, "u1")), "usenet")[0])

    grab = wanted.pick(home.session, SAM, home.book.id, release.id)

    assert grab.intent == "add"
    with pytest.raises(Refusal) as caught:
        wanted.pick(home.session, SAM, home.book.id, 999)
    assert caught.value.code == "release_not_found"


# --- the blocklist ----------------------------------------------------------------------------------------------------


def test_a_release_is_blocked_from_the_search_page_listed_and_unblocked_by_hand(home, csrf_token):
    sam = home.clients["Sam"]
    sam.get(f"/media/{home.book.id}/releases")
    release = next(r for r in home.session.scalars(select(wanted.Release)) if r.title == NAME)

    said = post(sam, csrf_token, f"/releases/{release.id}/block", referer=f"/media/{home.book.id}/releases",
                media_id=str(home.book.id), note="wrong edition")
    assert "Blocked. It will not be picked again." in said
    page = text(sam.get("/blocklist"))
    assert NAME in page and "Sam blocked this release" in page and "wrong edition" in page
    rows = re.findall(r'<tr id="release-\d+" class="(accepted|rejected)">(.*?)</tr>',
                      text(sam.get(f"/media/{home.book.id}/releases")), re.S)
    blocked = next(body for _, body in rows if NAME in body)
    assert "blocklist" in blocked

    entry = home.session.scalars(select(BlocklistEntry)).one()
    removed = post(sam, csrf_token, f"/blocklist/{entry.id}/remove", referer="/blocklist")
    assert "Removed from the blocklist" in removed and "Removed by Sam" in removed
    assert "Remove from the blocklist" not in removed
    again = post(sam, csrf_token, f"/blocklist/{entry.id}/remove", referer="/blocklist")
    assert "is not on the blocklist any more" in again


# --- cancel and the Activity page ------------------------------------------------------------------------------------


def test_a_download_can_be_cancelled_from_wanted_or_activity_and_nothing_is_blocklisted(home, csrf_token):
    sam = home.clients["Sam"]
    grabs.tick(home.session, NOW, transport=home.feed)
    home.session.commit()
    grab = home.session.scalars(select(Grab)).one()

    activity = text(sam.get("/activity"))
    assert "Downloading" in activity and NAME in activity and 'hx-get="/activity/grabs"' in activity
    assert "every 5s [document.visibilityState" in activity
    fragment = text(sam.get("/activity/grabs"))
    assert NAME in fragment and "<html" not in fragment

    said = post(sam, csrf_token, f"/grabs/{grab.id}/cancel", referer="/activity", back="/activity")
    assert "Cancelled" in said and "Nothing is downloading" in said
    assert home.session.scalars(select(BlocklistEntry)).all() == []
    assert "nothing left to cancel" in post(sam, csrf_token, f"/grabs/{grab.id}/cancel", referer="/wanted")


def test_a_plain_member_may_do_all_of_it_and_only_a_signed_in_one(home, csrf_token, app=None):
    anonymous = home.app.test_client()

    for path in ("/wanted", "/blocklist", f"/media/{home.book.id}/releases", "/activity/grabs"):
        assert anonymous.get(path).status_code in (302, 303, 401), path
    assert home.clients["Eve"].get(f"/media/{home.book.id}/releases").status_code == 200


def test_the_results_tables_stack_into_labelled_rows_on_a_phone(home):
    """#227: the release table keeps its columns on a wide screen and, below 40 rem, becomes one card for each release
    (the CSS is `table.stack`); each cell that is not the title says what it is and an empty one is not drawn."""
    sam = home.clients["Sam"]

    releases = text(sam.get(f"/media/{home.book.id}/releases"))
    wanted = text(sam.get("/wanted"))

    assert 'class="releases stack"' in releases and 'data-label="The library says"' in releases
    assert 'data-label="Size"' in releases and 'class="cell-actions"' in releases
    assert 'class="shelf wanted"' in wanted and "Search now" in wanted  # the wanted list is cards at every width
    css = sam.get("/static/app.css").get_data(as_text=True)
    assert "table.stack td[data-label]::before" in css and "max-width: 40rem" in css
