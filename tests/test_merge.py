"""Merging two media that are the same book, and splitting them again (#190, spec 4.10, slice 7).

The ticket's tests: a merge moves copies and identifiers and hides the loser, both pages say so, a merge is undone with
every moved row back where it was, and a media cannot be merged into itself, into a different kind or twice. The note
from #189 is tested too: a recycled copy of the media a merge empties moves with the rest and restores to the survivor.
"""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.ingestion import recycle
from libraryassembler.ingestion.models import Item
from libraryassembler.library import authors, browse, fields, merge, series as series_service
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Identifier, Media, RecycledCopy, SeriesMembership
from libraryassembler.provenance import Activity, history
from libraryassembler.provenance.vocabulary import ActivityKind
from sqlalchemy import select

from test_placement import ADMIN, KINGS, SAM, SANDERSON, arrive
from test_recycle import house, library, upload_as  # noqa: F401,F811  (fixtures)
from test_identification import epub
from test_undo import placed_book, refused

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")


def make(session, title, authors_="Brandon Sanderson", kind="book", **extra):
    return media_service.create_media(session, ADMIN, kind=kind, title=title, authors=authors_, **extra)


def rows(session, media_id):
    """Where everything a merge moves is, for one media: the ids, so a test can say it all came back."""
    return {
        "copies": sorted(session.scalars(select(Copy.id).where(Copy.media_id == media_id))),
        "recycled": sorted(session.scalars(select(RecycledCopy.id).where(RecycledCopy.media_id == media_id))),
        "identifiers": sorted(session.scalars(select(Identifier.id).where(Identifier.media_id == media_id))),
        "memberships": sorted((entry.id, entry.is_primary) for entry in session.scalars(
            select(SeriesMembership).where(SeriesMembership.media_id == media_id))),
        "items": sorted(session.scalars(select(Item.id).where(Item.media_id == media_id))),
    }


@pytest.fixture
def two(library):  # noqa: F811
    """A held book (the loser: it has a copy, an ISBN, a series place and is wanted) and an empty one to keep."""
    app, session, tmp = library
    arrival, item = placed_book(session, tmp)
    loser = session.get(Media, item.media_id)
    media_service.add_identifier(session, ADMIN, loser.id, "isbn", "9780306406157")
    series_service.link(session, ADMIN, loser.id, "The Stormlight Archive", position=1, primary=True)
    fields.edit(session, ADMIN, loser.id, {"wanted": True})
    survivor = make(session, "Way of Kings (second entry)", identifier_pairs=[("asin", "B003P2WO5E")])
    session.commit()
    return app, session, tmp, loser, survivor


# --- what a merge does -----------------------------------------------------------------------------------------------


def test_a_merge_moves_copies_identifiers_series_and_the_wanted_flag_and_hides_the_loser(two):
    app, session, tmp, loser, survivor = two
    before = rows(session, loser.id)
    assert before["copies"] and before["identifiers"] and before["memberships"] and before["items"]

    kept = merge.merge(session, ADMIN, loser.id, survivor.id)

    assert kept is survivor
    after = rows(session, survivor.id)
    assert after["copies"] == before["copies"] and after["items"] == before["items"]
    assert after["identifiers"][:1] and set(before["identifiers"]) <= set(after["identifiers"])
    assert [(entry[0], entry[1]) for entry in after["memberships"]] == before["memberships"]
    assert rows(session, loser.id) == {"copies": [], "recycled": [], "identifiers": [], "memberships": [], "items": []}
    assert survivor.wanted is True and loser.wanted is False
    assert (loser.merged_into_id, loser.merged_at is not None) == (survivor.id, True)
    assert {item.scheme for item in survivor.identifiers} == {"isbn", "asin"}
    assert (tmp / "books" / SANDERSON / KINGS).is_dir()  # nothing moved on disk


def test_the_loser_is_hidden_from_the_library_everywhere_it_is_listed(two):
    app, session, tmp, loser, survivor = two
    other = make(session, "Words of Radiance")

    merge.merge(session, ADMIN, loser.id, survivor.id)

    assert {row.id for row in browse.browse(session, "book").rows} == {survivor.id, other.id}
    assert browse.counts(session)[browse.MediaKind.BOOK] == 2
    assert browse.wanted_count(session) == 1
    assert {row.id for row in browse.browse(session, None, wanted_only=True, all_kinds=True).rows} == {survivor.id}
    assert [media.id for media in media_service.list_media(session).items] == [survivor.id, other.id]
    assert {media.id for media in authors.works_of(session, SANDERSON).works} == {survivor.id, other.id}
    assert all(entry.media_id != loser.id for entry in series_service.entries(
        session.scalars(select(SeriesMembership)).first().series))
    assert media_service.find_by_identifier(session, "isbn", "9780306406157").id == survivor.id
    assert media_service.get(session, loser.id) is loser  # its own page still answers


def test_a_series_the_survivor_is_already_in_keeps_its_place_and_a_moved_primary_steps_down(two):
    app, session, tmp, loser, survivor = two
    series_service.link(session, ADMIN, survivor.id, "The Stormlight Archive", position=7, primary=True)
    series_service.link(session, ADMIN, loser.id, "Cosmere", position=3, primary=True)
    mine = {entry.series.name: entry for entry in survivor.series_memberships}
    own_place = mine["The Stormlight Archive"]

    merge.merge(session, ADMIN, loser.id, survivor.id)

    by_name = {entry.series.name: entry for entry in survivor.series_memberships}
    assert set(by_name) == {"The Stormlight Archive", "Cosmere"}
    assert by_name["The Stormlight Archive"] is own_place and own_place.position == 7 and own_place.is_primary
    assert by_name["Cosmere"].position == 3 and by_name["Cosmere"].is_primary is False  # one primary at a time
    assert [entry.series.name for entry in loser.series_memberships] == ["The Stormlight Archive"]  # stays, hidden
    assert [entry.media_id for entry in series_service.entries(own_place.series)] == [survivor.id]


def test_fields_a_member_set_are_kept_on_the_survivor_and_the_losers_stay_on_its_record_and_in_history(two):
    app, session, tmp, loser, survivor = two
    fields.edit(session, SAM, survivor.id, {"description": "Mine."})
    fields.edit(session, SAM, loser.id, {"description": "Theirs.", "title": "Way of Kings, the first"})

    merge.merge(session, ADMIN, loser.id, survivor.id)

    assert (survivor.title, survivor.description) == ("Way of Kings (second entry)", "Mine.")
    assert (loser.title, loser.description) == ("Way of Kings, the first", "Theirs.")
    entity = session.scalar(select(history.Entity).where(history.Entity.kind == "media",
                                                         history.Entity.subject_id == str(survivor.id))
                            .order_by(history.Entity.id.desc()))
    assert entity.attributes["merged"] == loser.id
    assert entity.attributes["loser_values"]["title"] == "Way of Kings, the first"
    assert entity.attributes["loser_values"]["description"] == "Theirs."
    assert entity.attributes["moved"]["copies"] == 1


def test_a_merge_is_one_activity_that_used_both_media_and_both_histories_show_it(two):
    app, session, tmp, loser, survivor = two

    merge.merge(session, ADMIN, loser.id, survivor.id)

    for media in (survivor, loser):
        kinds = [item.kind for item in history.media_history(session, media.id).items]
        assert kinds.count(ActivityKind.MEDIA_MERGED.value) == 1
    activity = session.scalar(select(Activity).where(Activity.kind == ActivityKind.MEDIA_MERGED.value))
    assert activity.id == loser.merged_activity_id and activity.outcome == "succeeded"
    assert history.latest_value(session, survivor.id, "identifiers").attributes["value"] == [
        item.scheme + ":" + item.value for item in survivor.identifiers]
    assert history.latest_value(session, loser.id, "identifiers").attributes["value"] == []


def test_a_merged_media_cannot_be_changed_or_merged_again_and_the_reason_names_its_survivor(two):
    app, session, tmp, loser, survivor = two
    merge.merge(session, ADMIN, loser.id, survivor.id)

    with refused("media_merged") as caught:
        fields.edit(session, ADMIN, loser.id, {"title": "Changed"})
    assert "merged into “Way of Kings (second entry)”" in caught.refusal.detail
    with refused("media_merged"):
        media_service.add_identifier(session, ADMIN, loser.id, "isbn", "9780747532743")
    with refused("media_merged"):
        series_service.link(session, ADMIN, loser.id, "Cosmere")
    with refused("media_merged"):
        merge.merge(session, ADMIN, loser.id, make(session, "Another").id)  # the loser, twice
    with refused("media_merged"):
        merge.merge(session, ADMIN, make(session, "Third").id, loser.id)  # into one that is merged away
    assert survivor.merged_into_id is None


# --- what it refuses -------------------------------------------------------------------------------------------------


def test_a_media_is_not_merged_into_itself_into_another_kind_or_by_a_plain_member(two):
    app, session, tmp, loser, survivor = two
    audio = make(session, "The Way of Kings", kind="audiobook")
    snapshot = (rows(session, loser.id), rows(session, survivor.id), loser.wanted, survivor.wanted)

    with refused("merge_same_media"):
        merge.merge(session, ADMIN, loser.id, loser.id)
    with refused("merge_kind_differs") as caught:
        merge.merge(session, ADMIN, loser.id, audio.id)
    assert "A book and an audiobook are different media" in caught.refusal.detail
    with refused("merge_admin_only"):
        merge.merge(session, SAM, loser.id, survivor.id)
    with refused("media_not_found"):
        merge.merge(session, ADMIN, loser.id, 999)
    with refused("merge_admin_only"):
        merge.preview(session, SAM, loser.id, survivor.id)

    assert (rows(session, loser.id), rows(session, survivor.id), loser.wanted, survivor.wanted) == snapshot
    assert loser.merged_into_id is None
    assert not session.scalars(select(Activity).where(Activity.kind == ActivityKind.MEDIA_MERGED.value)).all()


# --- recycled copies (the note from #189) ----------------------------------------------------------------------------


def test_a_recycled_copy_of_the_emptied_media_moves_with_the_merge_and_restores_to_the_survivor(two):
    app, session, tmp, loser, survivor = two
    recycled = recycle.remove_copy(session, ADMIN, loser.copies[0].id)
    assert recycled.media_id == loser.id

    merge.merge(session, ADMIN, loser.id, survivor.id)

    assert recycled.media_id == survivor.id
    assert [one.id for one in recycle.of_media(session, survivor.id)] == [recycled.id]
    recycle.restore(session, ADMIN, recycled.id)
    assert session.get(Copy, recycled.restored_copy_id).media_id == survivor.id
    assert loser.copies == [] and [copy.id for copy in survivor.copies] == [recycled.restored_copy_id]


# --- undo ------------------------------------------------------------------------------------------------------------


def test_undo_puts_every_moved_row_back_where_it_was(two):
    app, session, tmp, loser, survivor = two
    series_service.link(session, ADMIN, survivor.id, "The Stormlight Archive", position=7, primary=True)
    series_service.link(session, ADMIN, loser.id, "Cosmere", position=3)
    recycled = recycle.remove_copy(session, ADMIN, loser.copies[0].id)
    arrive_second = arrive(session, "book", {"b.epub": epub("Elantris", ("Brandon Sanderson",))})
    session.commit()
    before = (rows(session, loser.id), rows(session, survivor.id), loser.wanted, survivor.wanted,
              [(entry.id, entry.media_id, entry.is_primary) for entry in session.scalars(select(SeriesMembership))])
    assert recycled.media_id == loser.id and arrive_second.items

    merge.merge(session, ADMIN, loser.id, survivor.id)
    back = merge.undo_merge(session, ADMIN, loser.id)

    assert back is loser
    after = (rows(session, loser.id), rows(session, survivor.id), loser.wanted, survivor.wanted,
             [(entry.id, entry.media_id, entry.is_primary) for entry in session.scalars(select(SeriesMembership))])
    assert after == before
    assert (loser.merged_into_id, loser.merged_at, loser.merged_activity_id, loser.merge_record) == (None,) * 4
    assert loser.id in {row.id for row in browse.browse(session, "book").rows}
    merged = session.get(Activity, session.scalar(select(Activity.id).where(
        Activity.kind == ActivityKind.MEDIA_MERGED.value)))
    undo = session.get(Activity, merged.invalidated_by_id)
    assert undo.kind == ActivityKind.UNDO.value  # an undo is a new activity that invalidates the one it reverses


def test_undo_follows_a_copy_that_was_removed_or_restored_after_the_merge(two):
    app, session, tmp, loser, survivor = two
    copy_id = loser.copies[0].id
    merge.merge(session, ADMIN, loser.id, survivor.id)
    first = recycle.remove_copy(session, ADMIN, copy_id)
    recycle.restore(session, ADMIN, first.id)
    second = recycle.remove_copy(session, ADMIN, first.restored_copy_id)
    assert (first.media_id, second.media_id) == (survivor.id, survivor.id)

    merge.undo_merge(session, ADMIN, loser.id)

    assert (first.media_id, second.media_id) == (loser.id, loser.id)
    assert rows(session, survivor.id)["recycled"] == [] and rows(session, survivor.id)["copies"] == []
    recycle.restore(session, ADMIN, second.id)
    assert session.get(Copy, second.restored_copy_id).media_id == loser.id


def test_undo_leaves_what_was_added_to_the_survivor_after_the_merge_and_its_own_wanted_choice(two):
    app, session, tmp, loser, survivor = two
    merge.merge(session, ADMIN, loser.id, survivor.id)
    media_service.add_identifier(session, ADMIN, survivor.id, "isbn", "9780747532743")
    fields.edit(session, SAM, survivor.id, {"wanted": False})
    fields.edit(session, SAM, survivor.id, {"wanted": True})  # a member chose, after the merge

    merge.undo_merge(session, ADMIN, loser.id)

    assert survivor.wanted is True and loser.wanted is True
    assert {item.scheme + item.value for item in survivor.identifiers} == {"asinB003P2WO5E", "isbn9780747532743"}
    assert [item.value for item in loser.identifiers] == ["9780306406157"]


def test_undo_gives_the_survivors_wanted_flag_back_when_the_merge_set_it(two):
    app, session, tmp, loser, survivor = two
    assert survivor.wanted is False

    merge.merge(session, ADMIN, loser.id, survivor.id)
    assert survivor.wanted is True
    merge.undo_merge(session, ADMIN, loser.id)

    assert survivor.wanted is False and loser.wanted is True


def test_undo_is_refused_changing_nothing_when_not_merged_for_a_member_and_while_the_survivor_is_merged(two):
    app, session, tmp, loser, survivor = two
    with refused("merge_not_merged"):
        merge.undo_merge(session, ADMIN, loser.id)
    merge.merge(session, ADMIN, loser.id, survivor.id)
    with refused("merge_admin_only"):
        merge.undo_merge(session, SAM, loser.id)
    bigger = make(session, "The Way of Kings, omnibus")
    merge.merge(session, ADMIN, survivor.id, bigger.id)
    state = rows(session, bigger.id), rows(session, loser.id)

    with refused("merge_undo_blocked") as caught:
        merge.undo_merge(session, ADMIN, loser.id)

    assert "Undo that merge first" in caught.refusal.detail
    assert (rows(session, bigger.id), rows(session, loser.id)) == state and loser.merged_into_id == survivor.id
    merge.undo_merge(session, ADMIN, survivor.id)  # in the other order it works, one at a time
    merge.undo_merge(session, ADMIN, loser.id)
    assert loser.merged_into_id is None and survivor.merged_into_id is None
    with refused("merge_not_merged"):
        merge.undo_merge(session, ADMIN, loser.id)


# --- the pages -------------------------------------------------------------------------------------------------------


def text(response):
    return html.unescape(response.get_data(as_text=True))


@pytest.fixture
def pages(house, add_member, sign_in, csrf_token):  # noqa: F811
    """The household with an admin, Ana, signed in: two books made by hand, the first held and with an ISBN."""
    app, clients, tmp, writer, reader = house
    add_member(app, "Ana", role="admin")
    ana = app.test_client()
    assert sign_in(ana, "Ana").status_code == 303
    upload_as(clients["Sam"], csrf_token, epub(KINGS, (SANDERSON,)))
    token = csrf_token(ana, "/add")
    ana.post("/add/manual", data={"csrf_token": token, "kind": "book", "title": "Way of Kings, second",
                                  "authors": SANDERSON, "asin": "B003P2WO5E"})
    ana.post("/add/manual", data={"csrf_token": token, "kind": "audiobook", "title": "The Way of Kings",
                                  "authors": SANDERSON})
    key_page = lambda: ana.post("/account/keys", data={  # noqa: E731
        "csrf_token": csrf_token(ana, "/account"), "label": "admin", "scope": "read_write", "expiry": "never"})
    key_page()
    admin_key = KEY_SHAPE.findall(ana.get("/account").get_data(as_text=True))[-1]
    return app, clients, ana, admin_key, writer, csrf_token


def test_the_media_page_offers_merging_to_an_admin_only(pages):
    app, clients, ana, key, writer, csrf = pages

    assert "Merge into another media" in text(ana.get("/media/2"))
    assert "Merge into another media" not in text(clients["Sam"].get("/media/2"))


def test_the_picker_searches_the_same_kind_and_the_confirmation_says_what_moves(pages):
    app, clients, ana, key, writer, csrf = pages

    nothing = text(ana.get("/media/1/merge"))
    assert "Find the one to keep" in nothing and "Merge into this one" not in nothing
    found = text(ana.get("/media/1/merge?q=way"))
    assert "Way of Kings, second" in found and "/media/1/merge/2" in found
    assert "/media/1/merge/1" not in found  # not itself,
    assert "/merge/3" not in found  # and not the audiobook: only the same kind

    sure = text(ana.get("/media/1/merge/2"))
    assert "You are about to merge" in sure and "1 copy held (the files stay where they are)" in sure
    assert "Where they disagree" in sure and "Way of Kings, second" in sure
    assert "Merge “The Way of Kings” into “Way of Kings, second”" in sure
    sam = clients["Sam"].get("/media/1/merge/2")
    assert sam.status_code == 303 and "is for an admin" in text(clients["Sam"].get(sam.headers["Location"]))


def test_merging_on_the_page_hides_the_loser_says_so_on_both_pages_and_undo_splits_them(pages):
    app, clients, ana, key, writer, csrf = pages
    token = csrf(ana, "/media/1/merge/2")

    done = ana.post("/media/1/merge", data={"csrf_token": token, "into": "2"})

    assert done.status_code == 303 and done.headers["Location"].endswith("/media/2#flash")
    survivor = text(ana.get("/media/2"))
    assert "Merged into this one" in survivor and "The Way of Kings" in survivor and "held" in survivor.split("<h2>")[0]
    loser = text(ana.get("/media/1"))
    assert "This media was merged into" in loser and "Way of Kings, second" in loser and "Undo the merge" in loser
    assert "Remove this copy" not in loser and "Edit</a>" not in loser
    home = text(ana.get("/?kind=book"))
    assert "Way of Kings, second" in home and "/media/1\"" not in home
    again = ana.post("/media/1/merge", data={"csrf_token": token, "into": "2"})
    assert "was merged into" in text(ana.get(again.headers["Location"]))

    undone = ana.post("/media/1/merge/undo", data={"csrf_token": csrf(ana, "/media/1")})

    assert undone.headers["Location"].endswith("/media/1#flash")
    assert "This media was merged into" not in text(ana.get("/media/1"))
    assert "/media/1\"" in text(ana.get("/?kind=book"))
    assert "Merged into this one" not in text(ana.get("/media/2"))


def test_a_member_cannot_merge_or_undo_on_the_page(pages):
    app, clients, ana, key, writer, csrf = pages
    sam = clients["Sam"]

    refused_post = sam.post("/media/1/merge", data={"csrf_token": csrf(sam, "/media/1"), "into": "2"})

    assert "is for an admin" in text(sam.get(refused_post.headers["Location"]))
    assert "merged into" not in text(sam.get("/media/1")).lower().split("<h2>")[0]


# --- the API ---------------------------------------------------------------------------------------------------------


def test_the_api_merges_and_undoes_for_an_admins_read_write_key_and_refuses_the_rest(pages):
    app, clients, ana, key, writer, csrf = pages
    call = lambda method, token, path, **extra: getattr(app.test_client(), method)(  # noqa: E731
        path, headers={"Authorization": f"Bearer {token}"}, **extra)

    assert call("post", writer, "/api/v1/media/1/merge", json={"into": 2}).get_json()["reason"] == "merge_admin_only"
    assert call("post", "la_bad", "/api/v1/media/1/merge", json={"into": 2}).status_code == 401
    assert call("post", key, "/api/v1/media/1/merge", json={}).status_code == 400
    assert call("post", key, "/api/v1/media/1/merge", json={"into": 1}).get_json()["reason"] == "merge_same_media"
    kind = call("post", key, "/api/v1/media/1/merge", json={"into": 3})
    assert (kind.status_code, kind.get_json()["reason"]) == (409, "merge_kind_differs")
    assert call("post", key, "/api/v1/media/1/merge", json={"into": 99}).status_code == 404

    merged = call("post", key, "/api/v1/media/1/merge", json={"into": 2})
    assert merged.status_code == 200
    survivor = merged.get_json()
    assert survivor["id"] == 2 and survivor["held"] is True and survivor["merged_into"] is None
    assert [copy["id"] for copy in survivor["copies"]] == [1]
    loser = call("get", key, "/api/v1/media/1").get_json()
    assert (loser["merged_into"], loser["held"], loser["copies"], loser["identifiers"]) == (2, False, [], [])
    assert [media["id"] for media in call("get", key, "/api/v1/media").get_json()["items"]] == [2, 3]
    again = call("post", key, "/api/v1/media/1/merge", json={"into": 2})
    assert (again.status_code, again.get_json()["reason"]) == (409, "media_merged")
    assert call("patch", key, "/api/v1/media/1", json={"title": "x"}).get_json()["reason"] == "media_merged"

    assert call("post", writer, "/api/v1/media/1/merge/undo").get_json()["reason"] == "merge_admin_only"
    back = call("post", key, "/api/v1/media/1/merge/undo")
    assert back.status_code == 200 and back.get_json()["merged_into"] is None
    assert [copy["id"] for copy in back.get_json()["copies"]] == [1]
    nothing = call("post", key, "/api/v1/media/1/merge/undo")
    assert (nothing.status_code, nothing.get_json()["reason"]) == (409, "merge_not_merged")


def test_the_merge_endpoints_are_in_the_openapi_document(house):  # noqa: F811
    app, *_ = house

    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert set(paths["/api/v1/media/{media_id}/merge"]) == {"post"}
    assert set(paths["/api/v1/media/{media_id}/merge/undo"]) == {"post"}
