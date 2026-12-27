"""The setup checklist and the banners for missing prerequisites (#123, spec section 5).

The ticket's tests: a fresh library shows the checklist to an admin and not to a member; saving a root ticks its item;
a missing root shows the banner on that kind's pages.
"""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.database import session_scope
from libraryassembler.library import MediaKind, checklist, prerequisites, roots
from libraryassembler.members import Acting, service as members
from libraryassembler.provenance import history
from libraryassembler.provenance.vocabulary import ActivityKind
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings

BOOKS, AUDIO = MediaKind.BOOK, MediaKind.AUDIOBOOK


@pytest.fixture
def house(ready_app, add_member, sign_in):
    add_member(ready_app, "Ana", role="admin")
    add_member(ready_app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = ready_app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return ready_app, browsers


def home(client) -> str:
    return html.unescape(client.get("/").get_data(as_text=True))


def text_of(page: str) -> str:
    """A page as words: the tags taken out and the spaces made single."""
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


def save(app, changes: dict):
    with app.app_context(), session_scope(app) as session:
        return settings.change(session, Acting.of(members.find(session, "Ana")), changes)


def item(page: str, key: str) -> str:
    start = page.index(f'id="check-{key}"')
    return page[start:page.index("</li>", start)]


# --- who sees it ------------------------------------------------------------------------------------------------


def test_a_fresh_library_shows_the_checklist_to_an_admin(house):
    app, browsers = house

    page = home(browsers["Ana"])

    assert 'id="setup-checklist"' in page
    for key in ("roots", "metadata", "downloading", "adoption", "drop_folder", "notifications", "members"):
        assert f'id="check-{key}"' in page, key


def test_a_member_does_not_see_the_checklist(house):
    app, browsers = house

    page = home(browsers["Sam"])

    assert 'id="setup-checklist"' not in page and "Setting up" not in page
    assert browsers["Sam"].get("/checklist").status_code == 403


def test_the_items_come_in_the_order_of_section_5(house):
    app, browsers = house

    with app.app_context(), session_scope(app) as session:
        keys = [entry.key for entry in checklist.items(session)]

    assert keys == ["roots", "metadata", "downloading", "adoption", "drop_folder", "notifications", "members"]


def test_each_item_says_if_it_is_needed_and_what_state_it_is_in(house):
    app, browsers = house

    page = home(browsers["Ana"])

    assert "Library roots</strong>\n    (needed): <span class=\"state\">not done</span>" in item(page, "roots")
    assert "(optional)" in item(page, "metadata") and "(needed)" in item(page, "downloading")


def test_an_item_that_belongs_to_a_later_slice_says_not_available_yet_and_does_not_link(house):
    app, browsers = house

    page = home(browsers["Ana"])

    for key, slice_name in (("adoption", "slice 11"), ("notifications", "slice 12")):
        text = item(page, key)
        assert "not available yet" in text and slice_name in text and "<a " not in text, key


def test_each_item_that_can_be_done_now_links_to_its_settings_page(house):
    app, browsers = house

    page = home(browsers["Ana"])

    assert 'href="/settings/library">Do this' in item(page, "roots")
    assert 'href="/settings/metadata">Do this' in item(page, "metadata")
    assert 'href="/settings/library">Do this' in item(page, "drop_folder")


def test_more_members_is_not_done_until_there_is_more_than_one(ready_app, add_member, sign_in):
    add_member(ready_app, "Ana", role="admin")
    client = ready_app.test_client()
    sign_in(client, "Ana")

    alone = home(client)
    add_member(ready_app, "Sam", role="member")
    together = home(client)

    assert 'href="/settings/members">Do this' in item(alone, "members")
    assert '<span class="state">done</span>' in item(together, "members")


# --- saving ticks items -------------------------------------------------------------------------------------------


def test_saving_a_root_ticks_the_roots_item(house, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()
    assert "not done" in item(home(browsers["Ana"]), "roots")

    save(app, {"books_root": str(root)})

    text = item(home(browsers["Ana"]), "roots")
    assert '<span class="state">done</span>' in text and "Books: set up" in text and "Audiobooks: not set up" in text
    assert 'href="/settings/library">Change' in text


def test_the_other_items_tick_when_their_settings_are_made(house, tmp_path, add_member):
    app, browsers = house
    drop = tmp_path / "drop"
    drop.mkdir()

    save(app, {"hardcover_token": "x" * 20, "drop_folder": str(drop)})
    add_member(app, "Bo", role="member")
    page = home(browsers["Ana"])

    for key in ("metadata", "drop_folder", "members"):
        assert '<span class="state">done</span>' in item(page, key), key


def test_the_checklist_stays_while_a_needed_item_is_not_done(house, tmp_path):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()
    save(app, {"books_root": str(root)})

    assert 'id="setup-checklist"' in home(browsers["Ana"]), "the download client is needed and is not available yet"


def test_once_every_needed_item_is_done_the_checklist_leaves_the_home_page(house, tmp_path, monkeypatch):
    app, browsers = house
    root = tmp_path / "ebooks"
    root.mkdir()
    save(app, {"books_root": str(root)})
    monkeypatch.setitem(checklist.LATER, "downloading", None)  # as if retrieval existed
    monkeypatch.setattr(checklist.settings, "get", checklist.settings.get)
    original = checklist.items

    def with_downloading_done(session):
        from dataclasses import replace

        return [replace(entry, done=True, unavailable=None) if entry.key == "downloading" else entry
                for entry in original(session)]

    monkeypatch.setattr(checklist, "items", with_downloading_done)

    assert 'id="setup-checklist"' not in home(browsers["Ana"])


def test_required_done_counts_an_unavailable_item_as_not_done():
    from libraryassembler.library.checklist import Item, required_done

    done = Item("a", "A", "", True, None, True)
    waiting = Item("b", "B", "", True, None, True, unavailable="later")
    optional = Item("c", "C", "", False, None, False)

    assert required_done([done, optional]) is True
    assert required_done([done, waiting]) is False


# --- dismissing optional items -------------------------------------------------------------------------------------


def test_an_optional_item_can_be_dismissed_and_leaves_the_home_page(house, csrf_token):
    app, browsers = house

    response = browsers["Ana"].post("/checklist/dismiss/metadata",
                                    data={"csrf_token": csrf_token(browsers["Ana"], "/checklist")})

    assert response.status_code == 303
    assert 'id="check-metadata"' not in home(browsers["Ana"])
    assert 'id="check-roots"' in home(browsers["Ana"])


def test_a_dismissal_is_remembered_across_visits_and_recorded_in_history(house, csrf_token):
    app, browsers = house
    token = csrf_token(browsers["Ana"], "/checklist")
    browsers["Ana"].post("/checklist/dismiss/metadata", data={"csrf_token": token})

    with app.app_context(), session_scope(app) as session:
        assert settings.get(session, "checklist_dismissed") == ["metadata"]
        [item_] = history.activity_log(session, kind=ActivityKind.SETTINGS_CHANGE).items

    assert (item_.by, item_.through) == ("Ana", "web")


@pytest.mark.parametrize("key", ["roots", "downloading", "nothing-like-it"])
def test_a_needed_item_or_one_that_does_not_exist_cannot_be_dismissed(house, csrf_token, key):
    app, browsers = house

    response = browsers["Ana"].post(f"/checklist/dismiss/{key}",
                                    data={"csrf_token": csrf_token(browsers["Ana"], "/checklist")})

    assert response.status_code == 404
    with app.app_context(), session_scope(app) as session:
        assert settings.get(session, "checklist_dismissed") == []


def test_an_item_that_is_done_cannot_be_dismissed(house, csrf_token, tmp_path):
    app, browsers = house
    drop = tmp_path / "drop"
    drop.mkdir()
    save(app, {"drop_folder": str(drop)})

    response = browsers["Ana"].post("/checklist/dismiss/drop_folder",
                                    data={"csrf_token": csrf_token(browsers["Ana"], "/checklist")})

    assert response.status_code == 404


def test_the_checklist_page_shows_every_item_dismissed_ones_too_and_brings_them_back(house, csrf_token):
    app, browsers = house
    browsers["Ana"].post("/checklist/dismiss/metadata", data={"csrf_token": csrf_token(browsers["Ana"], "/checklist")})

    page = html.unescape(browsers["Ana"].get("/checklist").get_data(as_text=True))
    assert 'id="check-metadata"' in page and "dismissed" in item(page, "metadata")
    assert "Show the dismissed items again" in page

    browsers["Ana"].post("/checklist/reopen", data={"csrf_token": csrf_token(browsers["Ana"], "/checklist")})

    assert 'id="check-metadata"' in home(browsers["Ana"])
    assert "Show the dismissed items again" not in browsers["Ana"].get("/checklist").get_data(as_text=True)


def test_settings_links_to_the_checklist(house):
    app, browsers = house

    assert 'href="/checklist"' in browsers["Ana"].get("/settings").get_data(as_text=True)


def test_a_member_cannot_dismiss_or_reopen(house, csrf_token):
    app, browsers = house
    token = csrf_token(browsers["Sam"], "/account")

    assert browsers["Sam"].post("/checklist/dismiss/metadata", data={"csrf_token": token}).status_code == 403
    assert browsers["Sam"].post("/checklist/reopen", data={"csrf_token": token}).status_code == 403


def test_the_forms_need_their_tokens(house):
    app, browsers = house

    assert browsers["Ana"].post("/checklist/dismiss/metadata").status_code == 400
    assert browsers["Ana"].post("/checklist/reopen").status_code == 400


def test_the_checklist_works_with_no_script(house):
    app, browsers = house

    page = browsers["Ana"].get("/").get_data(as_text=True)

    assert page.count("<script") == 2  # the layout's own script and the vendored htmx
    # Every form that changes something carries its token; the library's search is a GET and has none.
    assert page.count('method="post"') == page.count('name="csrf_token"')


# --- each kind is set up or it says so -----------------------------------------------------------------------


def test_the_home_page_says_which_kinds_are_set_up(house, tmp_path):
    app, browsers = house
    root = tmp_path / "audiobooks"
    root.mkdir()
    page = home(browsers["Sam"])
    assert "no folder for ebooks yet" in text_of(page) and "no folder for audiobooks yet" in text_of(page)
    assert "Choose the folder" not in page and "Ask an admin" in text_of(page)

    save(app, {"audiobooks_root": str(root)})
    page = home(browsers["Ana"])

    assert "no folder for audiobooks" not in text_of(page) and "no folder for ebooks yet" in text_of(page)
    assert 'href="/settings/library#setting-books_root">Choose the folder' in page


@pytest.fixture
def pages(ready_app, add_member, sign_in):
    """Throwaway pages that need a root, as the request, upload and library pages will; Ana and Sam signed in."""
    app = ready_app

    @app.get("/_test/ebooks")
    @prerequisites.needs_root(BOOKS)
    def ebooks():
        from flask import render_template_string

        return render_template_string('{% extends "base.html" %}{% block content %}<p>ebook page</p>{% endblock %}')

    @app.post("/_test/ebooks")
    @prerequisites.needs_root(BOOKS)
    def ebooks_post():
        return "done"

    @app.get("/_test/both")
    @prerequisites.needs_root(BOOKS, AUDIO)
    def both():
        from flask import render_template_string

        return render_template_string('{% extends "base.html" %}{% block content %}<p>both page</p>{% endblock %}')

    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return app, browsers


def test_a_page_that_needs_a_missing_root_shows_a_banner_naming_it_with_a_link_to_the_fix(pages):
    app, browsers = pages

    page = html.unescape(browsers["Ana"].get("/_test/ebooks").get_data(as_text=True))

    assert 'class="banner"' in page and "Books are not set up: they have no root folder yet." in page
    assert 'href="/settings/library#setting-books_root">Set the ebook root' in page
    assert page.index('class="banner"') < page.index("ebook page")


def test_a_member_gets_the_banner_without_a_link_they_could_not_use(pages):
    app, browsers = pages

    page = html.unescape(browsers["Sam"].get("/_test/ebooks").get_data(as_text=True))

    assert "Ask an admin to set one." in page and "/settings/library" not in page


def test_the_banner_names_only_the_kinds_the_page_needs_that_are_missing(pages, tmp_path):
    app, browsers = pages
    root = tmp_path / "ebooks"
    root.mkdir()
    save(app, {"books_root": str(root)})

    page = html.unescape(browsers["Ana"].get("/_test/both").get_data(as_text=True))

    assert "Audiobooks are not set up" in page and "Books are not set up" not in page
    assert 'class="banner"' not in browsers["Ana"].get("/_test/ebooks").get_data(as_text=True)


def test_saving_the_root_takes_the_banner_away(pages, tmp_path):
    app, browsers = pages
    root = tmp_path / "ebooks"
    root.mkdir()
    assert 'class="banner"' in browsers["Ana"].get("/_test/ebooks").get_data(as_text=True)

    save(app, {"books_root": str(root)})

    assert 'class="banner"' not in browsers["Ana"].get("/_test/ebooks").get_data(as_text=True)


def test_a_change_on_a_page_that_needs_a_missing_root_is_refused_with_the_reason(pages, csrf_token, tmp_path):
    app, browsers = pages
    token = csrf_token(browsers["Ana"], "/_test/ebooks")

    refused = browsers["Ana"].post("/_test/ebooks", data={"csrf_token": token})
    root = tmp_path / "ebooks"
    root.mkdir()
    save(app, {"books_root": str(root)})
    token = csrf_token(browsers["Ana"], "/_test/ebooks")
    allowed = browsers["Ana"].post("/_test/ebooks", data={"csrf_token": token})

    assert refused.status_code == 409
    assert "Books are not set up yet: they have no root folder." in html.unescape(refused.get_data(as_text=True))
    assert allowed.get_data(as_text=True) == "done"


def test_a_page_that_needs_no_root_has_no_banner(house):
    app, browsers = house

    assert 'class="banner"' not in browsers["Ana"].get("/").get_data(as_text=True)
    assert 'class="banner"' not in browsers["Ana"].get("/account").get_data(as_text=True)


def test_a_service_asks_for_a_root_before_it_acts_on_a_kind(house, tmp_path):
    app, browsers = house

    with app.app_context(), session_scope(app) as session:
        with pytest.raises(Refusal) as refused:
            prerequisites.require_root(session, AUDIO)
    assert refused.value.code == "kind_not_set_up" and refused.value.status == 409
    root = tmp_path / "audiobooks"
    root.mkdir()
    save(app, {"audiobooks_root": str(root)})
    with app.app_context(), session_scope(app) as session:
        prerequisites.require_root(session, AUDIO)
        assert roots.root_for(session, AUDIO) == root


def test_the_api_would_say_the_same_thing_as_problem_details(house):
    app, browsers = house

    refusal = Refusal("kind_not_set_up", {"kind": "Audiobooks"})

    assert refusal.detail == ("Audiobooks are not set up yet: they have no root folder. An admin can set one under "
                              "Settings, Library.")


def test_the_summary_counts_what_is_left_not_everything_listed(ready_app, add_member, sign_in, tmp_path):
    """#169: after the roots are set, the header said "7 items left" with two of them done."""
    import re

    from libraryassembler.database import session_scope
    from libraryassembler.members import Acting
    from libraryassembler.settings import service as settings

    add_member(ready_app, "Ana", role="admin")
    ana = ready_app.test_client()
    sign_in(ana, "Ana")

    def summary() -> str:
        page = ana.get("/").get_data(as_text=True)
        return re.search(r"<summary>(.*?)</summary>", page, re.S).group(1)

    before = summary()
    for name in ("books", "audio"):
        (tmp_path / name).mkdir()
    with ready_app.app_context(), session_scope(ready_app) as session:
        settings.change(session, Acting.command_line(), {"books_root": str(tmp_path / "books"),
                                                         "audiobooks_root": str(tmp_path / "audio")})
    after = summary()

    first, second = (int(re.search(r"(\d+) items? left", text).group(1)) for text in (before, after))
    assert second == first - 1  # the one item that Library roots was
    done = lambda text: int(re.search(r"\((\d+) of \d+ done\)", text).group(1))  # noqa: E731
    assert (done(before), done(after)) == (done(before), done(before) + 1)
