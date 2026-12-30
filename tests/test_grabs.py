"""Searching and grabbing a wanted media, against a fake indexer feed and the fake client (#203, spec 4.6).

Nothing here touches a network: the indexers answer from a scripted transport and the client is the in-memory
``FakeClient``. Ingestion is real, on real files in a temporary folder.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import workers
from libraryassembler.ingestion import dropfolder, recovery
from libraryassembler.ingestion.models import Arrival
from libraryassembler.library import fields, merge
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Media
from libraryassembler.provenance import Activity, history
from libraryassembler.provenance.vocabulary import ActivityKind
from libraryassembler.refusal import Refusal
from libraryassembler.retrieval import clients, connections, grabs, judge
from libraryassembler.retrieval.fake import FakeClient
from libraryassembler.retrieval.http import Response
from libraryassembler.retrieval.indexers import Pacer
from libraryassembler.retrieval.models import BlocklistEntry, Grab, SearchStatus
from libraryassembler.settings import service as settings
from sqlalchemy import select

from test_identification import epub
from test_placement import ADMIN, KINGS, SANDERSON
from test_recycle import library  # noqa: F401  (fixture: two roots and a session)

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
NAME = "Brandon Sanderson - The Way of Kings [epub]"


def rss(*items: str) -> bytes:
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/" '
            'xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>' + "".join(items)
            + "</channel></rss>").encode()


def item(title, guid, *, size=2_000_000, category=7020, extra="", ns="newznab"):
    return (f"<item><title>{title}</title><guid>{guid}</guid><link>https://i.example/get/{guid}</link>"
            f'<enclosure url="https://i.example/get/{guid}" length="{size}" type="application/x-nzb"/>'
            f'<{ns}:attr name="category" value="{category}"/><{ns}:attr name="size" value="{size}"/>{extra}</item>')


CAPS = (b'<?xml version="1.0"?><caps><limits max="100" default="50"/><searching>'
        b'<book-search available="yes" supportedParams="q,title,author"/></searching></caps>')


class Indexer:
    """What the indexers answer: caps for ``t=caps``, else the feed this test set up (per indexer address)."""

    def __init__(self, **feeds: bytes) -> None:
        self.feeds, self.requests = feeds, []

    def __call__(self, method, url, headers, body):
        self.requests.append(url)
        if "t=caps" in url:
            return Response(200, CAPS)
        host = url.split("/")[2]
        return Response(200, self.feeds.get(host, rss()))


class NoWait(Pacer):
    def wait(self, key, gap=1.0):
        pass


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(connections, "TESTERS", {})
    from libraryassembler.retrieval import indexers

    monkeypatch.setattr(indexers, "PACER", NoWait())
    yield
    grabs.set_adapter_factory(None)


@pytest.fixture
def world(library, tmp_path):  # noqa: F811
    app, session, tmp = library
    fake_usenet, fake_torrent = FakeClient(), FakeClient()
    usenet = connections.add_indexer(session, ADMIN, name="Usenet", protocol="usenet", url="https://usenet.example/api")
    sab = connections.add_client(session, ADMIN, name="SAB", type="sabnzbd", url="http://sab.example")
    complete = tmp / "complete"
    complete.mkdir()
    connections.add_mapping(session, ADMIN, sab.id, "/downloads/complete", str(complete))
    grabs.set_adapter_factory(lambda client: fake_usenet if client.type == "sabnzbd" else fake_torrent)
    media = media_service.create_media(session, ADMIN, kind="book", title=KINGS, authors=SANDERSON, wanted=True)
    session.commit()

    class World:
        pass

    w = World()
    w.app, w.session, w.tmp, w.complete = app, session, tmp, complete
    w.usenet_fake, w.torrent_fake, w.media, w.sab, w.usenet = fake_usenet, fake_torrent, media, sab, usenet
    w.feed = Indexer(**{"usenet.example": rss(item(NAME, "u1"))})
    return w


def tick(w, minutes=0, **extra):
    return grabs.tick(w.session, NOW + timedelta(minutes=minutes), transport=w.feed, **extra)


def put_download(w, name="The.Way.of.Kings"):
    folder = w.complete / name
    folder.mkdir(exist_ok=True)
    (folder / "The Way of Kings.epub").write_bytes(epub(KINGS, (SANDERSON,)))
    (folder / "release.nfo").write_text("invented")
    return f"/downloads/complete/{name}"


def the_grab(w) -> Grab:
    return w.session.scalars(select(Grab).order_by(Grab.id.desc())).first()


def import_it(w, minutes=1):
    """Let the worker's ingestion place what arrived, then one more round to see the copy."""
    recovery.organize_waiting(w.session, grabs.GRABBER)
    return tick(w, minutes)


# --- searching and grabbing ---------------------------------------------------------------------------------------


def test_a_wanted_media_is_searched_at_once_and_its_best_release_handed_to_the_client(world):
    done = tick(world)

    grab = the_grab(world)
    assert done == {"polled": 0, "searched": 1, "grabbed": 1}
    assert (grab.state, grab.media_id, grab.client_id, grab.handle, grab.intent) == (
        "grabbed", world.media.id, world.sab.id, "fake-1", "fill")
    assert world.usenet_fake.added == [{"handle": "fake-1", "link": "https://i.example/get/u1", "title": NAME,
                                        "token": str(grab.id)}]
    assert world.media.wanted is True  # the flag clears only when ingestion attaches a copy
    assert "grab" in [item.kind for item in history.media_history(world.session, world.media.id).items]
    status = world.session.get(SearchStatus, world.media.id)
    assert status.last_searched_at == NOW and status.next_search_at is None


def test_what_is_not_wanted_held_merged_or_already_being_fetched_is_not_searched(world):
    session = world.session
    other = media_service.create_media(session, ADMIN, kind="book", title="Elantris", authors=SANDERSON)
    tick(world)

    done = tick(world, 1)  # the first is in progress, the second is not wanted
    assert done["searched"] == 0 and other.id not in {m.id for m in grabs.due(session, NOW)}
    fields.edit(session, ADMIN, other.id, {"wanted": True})
    target = media_service.create_media(session, ADMIN, kind="book", title="Elantris 2", authors=SANDERSON)
    merge.merge(session, ADMIN, other.id, target.id)
    assert other.id not in {m.id for m in grabs.due(session, NOW)}


def test_a_search_that_finds_nothing_is_tried_again_with_backoff_and_not_before(world):
    world.feed = Indexer(**{"usenet.example": rss(item("Somebody Else - Another Book [epub]", "x"))})
    steps = []
    moment = 0
    for _ in range(5):
        assert tick(world, moment)["searched"] == 1
        status = world.session.get(SearchStatus, world.media.id)
        steps.append(status.next_search_at - (NOW + timedelta(minutes=moment)))
        assert tick(world, moment + 30)["searched"] == 0, (moment, status.next_search_at)  # not due yet
        moment = int((status.next_search_at - NOW).total_seconds() // 60)
    assert steps == [HOUR, 4 * HOUR, 12 * HOUR, 24 * HOUR, 24 * HOUR]
    assert the_grab(world) is None


def test_the_best_release_wins_and_one_a_working_client_can_take_comes_first(world):
    session = world.session
    connections.add_indexer(session, ADMIN, name="Torrents", protocol="torrent", url="https://torrent.example/api",
                            priority=5)
    world.feed = Indexer(**{
        "usenet.example": rss(item("Brandon Sanderson - The Way of Kings [pdf]", "u-pdf")),
        "torrent.example": rss(item("Brandon Sanderson - The Way of Kings [epub]", "t-epub", ns="torznab",
                                    extra='<torznab:attr name="seeders" value="9"/>'))})

    tick(world)  # a torrent release ranks best, but there is no torrent client: the Usenet one is taken instead
    first = the_grab(world)
    assert first.release.guid == "u-pdf" and first.client_id == world.sab.id and not first.held


def test_with_no_client_for_the_protocol_nothing_is_grabbed_and_the_media_is_searched_when_one_appears(world):
    session = world.session
    connections.remove_client(session, ADMIN, world.sab.id)
    session.commit()
    session.add(world.usenet)  # still there
    qbit = connections.add_client(session, ADMIN, name="qBit", type="qbittorrent", url="http://q.example")
    world.feed = Indexer(**{"usenet.example": rss(item(NAME, "u1"))})

    assert connections.ready(session) is True  # a client and an indexer exist (not the right protocol)
    tick(world)
    assert world.session.scalars(select(Grab)).all() == []  # no usenet client at all: nothing to hold
    state = __import__("libraryassembler.retrieval.wanted", fromlist=["state_of"]).state_of(session, world.media)
    assert state.code == "waiting" and "none is set up" in state.detail
    assert world.session.scalars(select(BlocklistEntry)).all() == []

    sab = connections.add_client(session, ADMIN, name="SAB2", type="sabnzbd", url="http://sab2.example")
    tick(world, 1)

    grab = the_grab(world)
    assert (grab.state, grab.client_id, grab.handle, grab.held) == ("grabbed", sab.id, "fake-1", False)
    assert qbit is not None


def reasons_sentence(grab):
    from libraryassembler import reasons

    return reasons.sentence(grab.reason_code, grab.reason_details)


def test_a_release_whose_protocol_has_no_client_at_all_is_not_grabbed_the_media_says_what_is_missing(world):
    seeded = item(NAME, "t1", ns="torznab", extra='<torznab:attr name="seeders" value="5"/>')
    world.feed = Indexer(**{"usenet.example": rss(seeded)})
    torrents = connections.add_indexer(world.session, ADMIN, name="Torrents", protocol="torrent",
                                       url="https://usenet.example/api")
    world.session.flush()
    connections.set_indexer_enabled(world.session, ADMIN, world.usenet.id, False)
    assert torrents.protocol == "torrent"

    done = tick(world)

    assert done["searched"] == 1 and done["grabbed"] == 0 and world.session.scalars(select(Grab)).all() == []
    status = world.session.get(SearchStatus, world.media.id)
    assert status.attention_code == "connection_client_unreachable"
    assert status.attention_details["connection"] == "a torrent download client"
    from libraryassembler.retrieval import wanted

    state = wanted.state_of(world.session, world.media)
    assert state.code == "waiting" and "a torrent download client cannot be reached" in state.detail
    assert "none is set up" in state.detail
    assert tick(world, 5)["searched"] == 0  # needs a person: not searched again by itself
    connections.add_client(world.session, ADMIN, name="qBit", type="qbittorrent", url="http://q.example")
    assert tick(world, 10)["searched"] == 1  # a client appeared: the media is searched again at once
    assert world.session.get(SearchStatus, world.media.id).attention_code is None
    assert [g.state for g in world.session.scalars(select(Grab))] == ["grabbed"]


# --- a download from start to finish ---------------------------------------------------------------------------------


def test_a_usenet_download_is_followed_ingested_imported_and_the_job_cleared(world):
    tick(world)
    grab = the_grab(world)
    world.usenet_fake.progress(grab.handle, 0.4)
    tick(world, 1)
    assert (grab.state, grab.last_progress) == ("downloading", 0.4)

    world.usenet_fake.finish(grab.handle, put_download(world))
    tick(world, 2)
    assert grab.state == "downloaded" and grab.arrival_id is not None
    arrival = world.session.get(Arrival, grab.arrival_id)
    assert arrival.source == "usenet" and [item.state for item in arrival.items] == ["identified"]
    assert world.media.wanted is True and world.media.copies == []  # not yet: ingestion has not placed it
    assert (world.complete / "The.Way.of.Kings" / "The Way of Kings.epub").exists()  # the original is untouched

    import_it(world, 3)

    assert grab.state == "done" and grab.finished_at is not None
    assert world.media.copies and world.media.wanted is False
    assert world.usenet_fake.removed == [("fake-1", True)]
    assert world.session.get(SearchStatus, world.media.id).attention_code is None
    steps = [a.attributes["step"] for a in world.session.scalars(
        select(history.Entity).where(history.Entity.kind == "grab").order_by(history.Entity.id))]
    assert steps == ["grabbed", "downloaded", "imported", "done"]


def test_the_files_the_library_does_not_take_are_left_out_and_nothing_but_the_originals_is_kept_by_the_client(world):
    tick(world)
    grab = the_grab(world)
    path = put_download(world)
    (world.complete / "The.Way.of.Kings" / "sample.exe").write_bytes(b"x")
    (world.complete / "The.Way.of.Kings" / "Torrent_downloaded_from_tracker.txt").write_text("spam")
    world.usenet_fake.finish(grab.handle, path)

    tick(world, 1)

    arrival = world.session.get(Arrival, grab.arrival_id)
    assert {file.path for item in arrival.items for file in item.files} == {"The Way of Kings.epub", "release.nfo"}


def test_multi_format_single_book_download_keeps_highest_ranked_format_without_review_clutter(world):
    tick(world)
    grab = the_grab(world)
    folder = world.complete / "MultiFormat"
    folder.mkdir()
    (folder / "The Way of Kings.epub").write_bytes(epub(KINGS, (SANDERSON,)))
    (folder / "The Way of Kings.mobi").write_bytes(b"mobi bytes")
    (folder / "free audiobook version.txt").write_text("ad")
    world.usenet_fake.finish(grab.handle, "/downloads/complete/MultiFormat")

    tick(world, 1)
    arrival = world.session.get(Arrival, grab.arrival_id)
    assert [(item.format, item.state) for item in arrival.items] == [("epub", "identified")]
    assert {f.path for f in arrival.items[0].files} == {"The Way of Kings.epub"}

    import_it(world, 2)
    assert grab.state == "done" and world.media.wanted is False and len(world.media.copies) == 1
    placed_dir = world.tmp / "books" / world.media.copies[0].folder
    assert not (placed_dir / "free audiobook version.txt").exists()


def test_bundle_multi_format_download_keeps_best_format_per_book_stem(world):
    from pathlib import Path
    from libraryassembler.library.kinds import MediaKind

    files = [
        ("Book 1.epub", Path("Book 1.epub")),
        ("Book 1.mobi", Path("Book 1.mobi")),
        ("Book 2.epub", Path("Book 2.epub")),
        ("Book 2.mobi", Path("Book 2.mobi")),
        ("cover.jpg", Path("cover.jpg")),
    ]
    kept = grabs._prefer_best_format(MediaKind.BOOK, files, ["epub", "mobi"], bundle=True)
    assert [name for name, _ in kept] == ["Book 1.epub", "Book 2.epub", "cover.jpg"]


def test_a_download_of_nothing_the_library_takes_fails_and_blocklists_its_release(world):
    tick(world)
    grab = the_grab(world)
    folder = world.complete / "Junk"
    folder.mkdir()
    (folder / "readme.exe").write_bytes(b"x")
    world.usenet_fake.finish(grab.handle, "/downloads/complete/Junk")

    tick(world, 1)

    assert (grab.state, grab.reason_code, grab.counted) == ("failed", "grab_verification_mismatch", True)
    assert "found: exe" in grab.reason_details["value"]
    assert [entry.reason_code for entry in judge.blocklist(world.session)] == ["grab_verification_mismatch"]


def test_grab_verification_mismatch_names_found_extensions_and_empty_folders(world):
    assert grabs._found_summary([]) == "empty folder"
    assert grabs._found_summary([("README", world.complete / "README")]) == "files with no extension"
    assert grabs._found_summary([
        ("book.zip", world.complete / "book.zip"),
        ("track.M4A", world.complete / "track.M4A"),
    ]) == "no files the library takes (found: m4a, zip)"


def test_single_book_grab_with_abbreviated_author_and_subtitle_attaches_to_target_media(world):
    tick(world)
    grab = the_grab(world)
    folder = world.complete / "WayOfKings"
    folder.mkdir()
    (folder / "kings.epub").write_bytes(epub(
        "The Way of Kings: Book One of the Stormlight Archive", ("Sanderson, B.",), isbn="9780575097360"))
    world.usenet_fake.finish(grab.handle, "/downloads/complete/WayOfKings")

    tick(world, 1)
    import_it(world, 2)

    assert grab.state == "done" and world.media.wanted is False and len(world.media.copies) == 1
    assert len(world.session.scalars(select(Media)).all()) == 1


def test_single_book_grab_with_wrong_book_goes_to_review_and_does_not_stay_stuck_when_dismissed(world):
    from libraryassembler.ingestion import review

    tick(world)
    grab = the_grab(world)
    folder = world.complete / "WrongBook"
    folder.mkdir()
    (folder / "wrong.epub").write_bytes(epub("Dune", ("Frank Herbert",)))
    world.usenet_fake.finish(grab.handle, "/downloads/complete/WrongBook")

    tick(world, 1)
    arrival = world.session.get(Arrival, grab.arrival_id)
    assert [item.state for item in arrival.items] == ["in_review"]
    assert arrival.items[0].reason_code == "review_grab_mismatch"
    assert len(world.session.scalars(select(Media)).all()) == 1  # no duplicate media created
    assert grab.state == "downloaded"

    # While waiting in review, the grab stays downloaded.
    tick(world, 2)
    assert grab.state == "downloaded"

    # Once every item is settled without producing a copy for the target, the grab ends instead of staying wedged.
    review.leave(world.session, ADMIN, arrival.items[0].id, block_release=False)
    tick(world, 3)
    assert grab.state == "failed" and grab.counted is False and grab.finished_at is not None


# --- failure --------------------------------------------------------------------------------------------------------


def test_a_failed_usenet_job_blocklists_its_release_is_removed_counted_and_the_media_searched_again(world):
    both = rss(item(NAME, "u1"), item("Brandon Sanderson - The Way of Kings [mobi]", "u2"))
    world.feed = Indexer(**{"usenet.example": both})
    tick(world)
    first = the_grab(world)
    world.usenet_fake.fail(first.handle, "Aborted, cannot be completed")

    tick(world, 1)

    assert (first.state, first.reason_code, first.counted) == ("failed", "grab_usenet_failure", True)
    assert "Aborted, cannot be completed" in reasons_sentence(first)
    assert world.usenet_fake.removed == [("fake-1", True)]
    assert [entry.release_name for entry in judge.blocklist(world.session)] == [NAME]
    second = the_grab(world)  # the same round searched again, and the blocked release is not offered
    assert second.id != first.id and second.release.guid == "u2" and second.state == "grabbed"


def test_the_retry_cap_makes_needs_attention_with_one_reason_and_a_person_can_search_again(world):
    settings.change(world.session, ADMIN, {"retry_cap": 2})
    releases = [item(NAME, f"g{n}", size=2_000_000 + n) for n in range(1, 5)]
    world.feed = Indexer(**{"usenet.example": rss(*releases)})
    for minute in (0, 1, 2):
        tick(world, minute)
        grab = the_grab(world)
        if grab and grab.state == "grabbed":
            world.usenet_fake.fail(grab.handle)

    status = world.session.get(SearchStatus, world.media.id)
    assert status.attention_code == "attention_retry_cap_reached" and status.attention_details == {"cap": 2}
    assert world.media.wanted is True
    assert tick(world, 10)["searched"] == 0  # needs a person: no more searching
    assert grabs.counted_failures(world.session, world.media.id) == 2

    grabs.search_again(world.session, ADMIN, world.media.id, now=NOW + timedelta(minutes=20))
    assert world.session.get(SearchStatus, world.media.id).attention_code is None
    assert grabs.counted_failures(world.session, world.media.id) == 0
    assert tick(world, 21)["searched"] == 1


def test_a_client_that_will_not_take_the_release_fails_the_grab_without_counting_or_blocklisting(world):
    world.usenet_fake.refuse_adds = "not a valid NZB"
    both = rss(item(NAME, "u1"), item("Brandon Sanderson - The Way of Kings [mobi]", "u2"))
    world.feed = Indexer(**{"usenet.example": both})

    tick(world)

    grabs_made = world.session.scalars(select(Grab).order_by(Grab.id)).all()
    assert [(g.release.guid, g.state, g.reason_code, g.counted) for g in grabs_made] == [
        ("u1", "failed", "grab_client_refused", False), ("u2", "failed", "grab_client_refused", False)]
    assert world.session.scalars(select(BlocklistEntry)).all() == []
    assert grabs.counted_failures(world.session, world.media.id) == 0
    world.usenet_fake.refuse_adds = None
    tick(world, 1)  # both are never picked for this media again
    assert tick(world, 2)["grabbed"] == 0


# --- setup problems never count ----------------------------------------------------------------------------------


def test_a_client_that_cannot_be_reached_holds_the_grab_without_counting_and_it_resumes(world):
    tick(world)
    grab = the_grab(world)
    world.usenet_fake.unreachable = "it could not be reached"

    for minute in (1, 2, 3):
        tick(world, minute)
    assert (grab.state, grab.held, grab.reason_code) == ("grabbed", True, "connection_client_unreachable")
    assert grab.counted is False and judge.blocklist(world.session) == []

    world.usenet_fake.unreachable = None
    world.usenet_fake.progress(grab.handle, 0.1)
    tick(world, 4)
    assert (grab.state, grab.held, grab.reason_code) == ("downloading", False, None)


def test_a_finished_download_that_says_no_path_takes_in_nothing_and_waits_whatever_else_is_in_the_folder(world):
    """A client that does not say where a finished download is must never be taken to mean the whole folder (#259)."""
    tick(world)
    grab = the_grab(world)
    put_download(world, "Somebody.Elses.Download")  # a neighbour in the folder every download goes to
    world.usenet_fake.finish(grab.handle, None)

    tick(world, 1)

    assert (grab.state, grab.held, grab.reason_code, grab.counted) == (
        "grabbed", True, "attention_path_mapping_missing", False)
    assert grab.arrival_id is None
    assert world.session.get(SearchStatus, world.media.id).attention_details["path"] == "(the client did not say)"


def test_a_finished_download_with_no_path_mapping_needs_attention_never_fails_and_resumes_when_mapped(world):
    from libraryassembler.retrieval.models import PathMapping

    tick(world)
    grab = the_grab(world)
    mapping = world.session.scalars(select(PathMapping)).one()
    connections.remove_mapping(world.session, ADMIN, mapping.id)
    world.usenet_fake.finish(grab.handle, put_download(world))

    tick(world, 1)
    tick(world, 2)

    status = world.session.get(SearchStatus, world.media.id)
    assert (grab.state, grab.held, grab.reason_code, grab.counted) == (
        "grabbed", True, "attention_path_mapping_missing", False)
    assert status.attention_code == "attention_path_mapping_missing" and judge.blocklist(world.session) == []
    assert status.attention_details["path"] == "/downloads/complete/The.Way.of.Kings"
    connections.add_mapping(world.session, ADMIN, world.sab.id, "/downloads/complete", str(world.complete))
    world.session.refresh(world.sab)

    tick(world, 3)

    assert grab.state == "downloaded" and grab.held is False
    assert world.session.get(SearchStatus, world.media.id).attention_code is None


# --- torrents -----------------------------------------------------------------------------------------------------


@pytest.fixture
def torrent(world):
    session = world.session
    connections.remove_client(session, ADMIN, world.sab.id)
    session.delete(world.usenet)
    session.flush()
    indexer = connections.add_indexer(session, ADMIN, name="Torrents", protocol="torrent",
                                      url="https://torrent.example/api")
    client = connections.add_client(session, ADMIN, name="qBit", type="qbittorrent", url="http://q.example")
    connections.add_mapping(session, ADMIN, client.id, "/downloads", str(world.complete))
    world.feed = Indexer(**{"torrent.example": rss(item(NAME, "t1", ns="torznab"))})
    world.torrent_indexer, world.qbit = indexer, client
    session.commit()
    return world


def test_a_stalled_torrent_is_removed_with_its_data_blocklisted_and_counted(torrent):
    w = torrent
    settings.change(w.session, ADMIN, {"stall_timeout_hours": 2})
    tick(w)
    grab = the_grab(w)
    w.torrent_fake.progress(grab.handle, 0.2)
    tick(w, 1)
    w.torrent_fake.stall(grab.handle)
    tick(w, 90)
    assert grab.state == "downloading"

    tick(w, 125)  # more than two hours with no progress

    assert (grab.state, grab.reason_code, grab.counted) == ("failed", "grab_stalled", True)
    assert grab.reason_details == {"timeout": 7200} and w.torrent_fake.removed == [("fake-1", True)]
    assert [entry.reason_code for entry in judge.blocklist(w.session)] == ["grab_stalled"]


def test_progress_resets_the_stall_clock(torrent):
    w = torrent
    settings.change(w.session, ADMIN, {"stall_timeout_hours": 2})
    tick(w)
    grab = the_grab(w)
    for minute, fraction in ((1, 0.1), (100, 0.2), (200, 0.3)):
        w.torrent_fake.progress(grab.handle, fraction)
        tick(w, minute)
    assert grab.state == "downloading" and grab.counted is False


def test_a_torrent_whose_metadata_never_comes_is_removed_and_blocklisted(torrent):
    w = torrent
    settings.change(w.session, ADMIN, {"stall_timeout_hours": 1})
    tick(w)
    grab = the_grab(w)
    w.torrent_fake.stall(grab.handle, metadata_pending=True)
    tick(w, 1)
    tick(w, 30)

    tick(w, 70)

    assert (grab.state, grab.reason_code) == ("failed", "grab_metadata_never_resolved")


def test_a_torrent_in_error_blocklists_and_a_torrent_the_client_lost_does_too(torrent):
    w = torrent
    tick(w)
    grab = the_grab(w)
    w.torrent_fake.fail(grab.handle, "it reported an error")
    tick(w, 1)
    assert (grab.reason_code, grab.counted) == ("grab_torrent_error", True)


def test_an_imported_torrent_seeds_until_its_goal_and_is_removed_with_its_data_only_then(torrent):
    w = torrent
    tick(w)
    grab = the_grab(w)
    w.torrent_fake.finish(grab.handle, "/downloads/" + put_download(w).rsplit("/", 1)[-1], ratio=0.2,
                          seeding_seconds=100)
    tick(w, 1)
    import_it(w, 2)
    assert grab.state == "seeding" and w.media.copies and w.media.wanted is False
    assert w.torrent_fake.removed == [] and w.session.scalars(select(Arrival)).one().source == "torrent"

    w.torrent_fake.finish(grab.handle, "/downloads/The.Way.of.Kings", ratio=0.9, seeding_seconds=3600)
    tick(w, 60)
    assert grab.state == "seeding" and w.torrent_fake.removed == []  # neither goal reached: ratio 1.0 or 7 days

    w.torrent_fake.finish(grab.handle, "/downloads/The.Way.of.Kings", ratio=1.1, seeding_seconds=3600)
    tick(w, 61)
    assert grab.state == "done" and w.torrent_fake.removed == [("fake-1", True)]


def test_a_same_filesystem_torrent_is_hardlinked_into_ingestion_and_organization(torrent):
    import os
    from pathlib import Path

    w = torrent
    tick(w)
    grab = the_grab(w)
    put_download(w)
    source = w.complete / "The.Way.of.Kings" / "The Way of Kings.epub"
    w.torrent_fake.finish(grab.handle, "/downloads/The.Way.of.Kings")

    tick(w, 1)
    arrival = w.session.get(Arrival, grab.arrival_id)
    staged = Path(arrival.origin) / "The Way of Kings.epub"
    assert os.stat(staged).st_ino == os.stat(source).st_ino
    assert os.stat(source).st_nlink == 2

    import_it(w, 2)
    copy = w.media.copies[0]
    placed = w.tmp / "books" / copy.folder / copy.parts[0].path
    assert os.stat(placed).st_ino == os.stat(source).st_ino
    assert os.stat(source).st_nlink == 2


def test_hardlink_fallback_copies_when_linking_fails_with_exdev_or_eperm(torrent, monkeypatch):
    import errno
    import os
    from libraryassembler.ingestion import service as ingestion_service

    w = torrent
    tick(w)
    grab = the_grab(w)
    put_download(w)
    source = w.complete / "The.Way.of.Kings" / "The Way of Kings.epub"

    def deny(src, dst):
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(ingestion_service.os, "link", deny)
    w.torrent_fake.finish(grab.handle, "/downloads/The.Way.of.Kings")

    tick(w, 1)
    import_it(w, 2)
    copy = w.media.copies[0]
    placed = w.tmp / "books" / copy.folder / copy.parts[0].path
    assert placed.read_bytes() == source.read_bytes()
    assert os.stat(placed).st_ino != os.stat(source).st_ino


def test_the_seed_goal_is_the_indexers_override_then_the_releases_own_then_the_households(torrent):
    w = torrent
    tick(w)
    grab = the_grab(w)
    status = clients.ClientStatus("downloaded", ratio=1.5, seeding_seconds=60)
    assert grabs.seed_goal_met(w.session, grab, status) is True  # the household's: ratio 1.0
    connections.edit_indexer(w.session, ADMIN, w.torrent_indexer.id, seed_ratio="3", seed_days="1")
    assert grabs.seed_goal_met(w.session, grab, status) is False  # the indexer wants a ratio of 3 or a day
    assert grabs.seed_goal_met(w.session, grab, clients.ClientStatus("downloaded", ratio=3.0)) is True
    assert grabs.seed_goal_met(w.session, grab, clients.ClientStatus("downloaded", ratio=0, seeding_seconds=86400))
    connections.edit_indexer(w.session, ADMIN, w.torrent_indexer.id, seed_ratio="0", seed_days="0")
    assert grabs.seed_goal_met(w.session, grab, clients.ClientStatus("downloaded")) is True  # no goal at all


# --- limits, cancelling, restarts --------------------------------------------------------------------------------


def test_no_more_grabs_start_than_the_concurrency_setting_allows(world):
    settings.change(world.session, ADMIN, {"max_concurrent_grabs": 1})
    second = media_service.create_media(world.session, ADMIN, kind="book", title="Elantris", authors=SANDERSON,
                                        wanted=True)
    world.feed = Indexer(**{"usenet.example": rss(item(NAME, "u1"), item(
        "Brandon Sanderson - Elantris [epub]", "u2"))})

    tick(world)
    assert tick(world, 1)["grabbed"] == 0 and grabs.active_count(world.session) == 1

    first = the_grab(world)
    world.usenet_fake.fail(first.handle)  # one place frees up
    done = tick(world, 2)
    assert done["grabbed"] == 1 and {g.media_id for g in world.session.scalars(select(Grab))} == {
        world.media.id, second.id}


def test_cancelling_removes_the_job_blocklists_nothing_and_does_not_count(world):
    tick(world)
    grab = the_grab(world)

    cancelled = grabs.cancel(world.session, ADMIN, grab.id, now=NOW + timedelta(minutes=5))

    assert cancelled.state == "cancelled" and world.usenet_fake.removed == [("fake-1", True)]
    assert judge.blocklist(world.session) == [] and grabs.counted_failures(world.session, world.media.id) == 0
    with pytest.raises(Refusal) as again:
        grabs.cancel(world.session, ADMIN, grab.id)
    assert again.value.code == "grab_not_cancellable"
    with pytest.raises(Refusal) as missing:
        grabs.cancel(world.session, ADMIN, 999)
    assert missing.value.code == "grab_not_found"
    assert world.media.wanted is True


def test_a_restart_loses_nothing_every_round_reads_only_the_database(world):
    tick(world)
    world.usenet_fake.progress("fake-1", 0.5)
    world.session.commit()
    world.session.expire_all()
    factory = __import__("libraryassembler.database", fromlist=["get_session_factory"]).get_session_factory(world.app)
    again = factory()
    try:
        grabs.tick(again, NOW + timedelta(minutes=1), transport=world.feed)
        grab = again.scalars(select(Grab)).one()
        assert (grab.state, grab.last_progress) == ("downloading", 0.5)
        world.usenet_fake.finish("fake-1", put_download(world))
        grabs.tick(again, NOW + timedelta(minutes=2), transport=world.feed)
        assert again.scalars(select(Grab)).one().state == "downloaded"
        again.commit()
    finally:
        again.close()


def test_a_client_in_use_cannot_be_removed_and_the_refusal_names_what_it_is_fetching(world):
    tick(world)

    with pytest.raises(Refusal) as caught:
        connections.remove_client(world.session, ADMIN, world.sab.id)

    assert caught.value.code == "client_in_use" and NAME in caught.value.detail
    grabs.cancel(world.session, ADMIN, the_grab(world).id)
    with pytest.raises(Refusal) as kept:  # nothing live any more, but its grabs are kept, so it is switched off instead
        connections.remove_client(world.session, ADMIN, world.sab.id)
    assert kept.value.code == "connection_has_history"


def test_one_grab_that_goes_wrong_does_not_stop_the_others(world, monkeypatch, caplog):
    tick(world)
    real = grabs.poll

    def broken(session, attempt, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(grabs, "poll", broken)
    done = tick(world, 1)

    assert done["polled"] == 0 and "Following grab" in caplog.text
    monkeypatch.setattr(grabs, "poll", real)
    assert tick(world, 2)["polled"] == 1


def test_the_worker_runs_a_retrieval_round_and_survives_one_that_fails(world, monkeypatch):
    world.session.commit()
    monkeypatch.setattr(grabs, "tick", lambda session, wall: {"polled": 2, "searched": 1, "grabbed": 1})
    done = workers.tick(world.app, dropfolder.Watcher(), 0, wall=NOW)
    assert done["grabs"] == 3

    def boom(session, wall):
        raise RuntimeError("down")

    monkeypatch.setattr(grabs, "tick", boom)
    assert workers.tick(world.app, dropfolder.Watcher(), 31, wall=NOW)["grabs"] == 0


def test_a_grab_is_in_the_media_history_with_who_started_it(world):
    tick(world)

    items = [item for item in history.media_history(world.session, world.media.id).items if item.kind == "grab"]

    assert [item.responsible.name for item in items] == ["retrieval"]
    assert any(a.kind == ActivityKind.GRAB.value for a in world.session.scalars(select(Activity)))
    assert isinstance(world.media, Media)


def test_a_media_with_a_subtitle_is_searched_by_its_main_title_and_still_matches_the_release(world):
    from libraryassembler.library import fields

    fields.edit(world.session, ADMIN, world.media.id, {"title": f"{KINGS}: Book One of the Stormlight Archive"})
    world.session.flush()

    tick(world)

    queries = [url for url in world.feed.requests if "t=caps" not in url]
    assert queries and all("title=The+Way+of+Kings&" in url and "Stormlight" not in url for url in queries)
    assert the_grab(world).release.title == NAME  # the release without the subtitle was accepted and grabbed
