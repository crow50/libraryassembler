"""The library pages: browse, the media page, add by hand, edit, revert, want, and the wanted list (#137).

The ticket's test: a member adds a book, finds it by search, edits its title, sees both values in History and
reverts, all through the pages and with no script. Around it: sorting, paging, search that treats what is typed as
text, the refusals said in the sentence of their reason, and who may do what.
"""
from __future__ import annotations

import html
import re

import pytest
from libraryassembler.database import session_scope
from libraryassembler.library import browse, media as media_service, series as series_service
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)


@pytest.fixture
def house(ready_app, add_member, sign_in):
    """Ana (admin) and Sam (member), each signed in."""
    app = ready_app
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browsers = {}
    for name in ("Ana", "Sam"):
        browsers[name] = app.test_client()
        assert sign_in(browsers[name], name).status_code == 303
    return app, browsers


def post(browser, csrf_token, path, form_page=None, **data):
    return browser.post(path, data={"csrf_token": csrf_token(browser, form_page or path), **data})


def text(response) -> str:
    return html.unescape(response.get_data(as_text=True))


def add_book(browser, csrf_token, **data):
    form = {"kind": "book", "title": "The Hobbit", "authors": "J. R. R. Tolkien", **data}
    return post(browser, csrf_token, "/add/manual", **form)


def media_id(response) -> int:
    return int(re.search(r"/media/(\d+)", response.headers["Location"]).group(1))


def seed(app, *items):
    """Make media straight through the service: ``(kind, title, authors)``."""
    with app.app_context(), session_scope(app) as session:
        return [media_service.create_media(session, SAM, kind=kind, title=title, authors=authors).id
                for kind, title, authors in items]


def titles(response) -> list[str]:
    page = html.unescape(response.get_data(as_text=True))
    return re.findall(r'class="book-title" href="[^"]*/media/\d+">([^<]*)</a>', page)


# --- the whole path, with no script ----------------------------------------------------------------------------------


def test_a_member_adds_a_book_finds_it_edits_the_title_sees_both_values_and_reverts(house, csrf_token):
    app, browsers = house
    sam = browsers["Sam"]

    added = add_book(sam, csrf_token, title="Hobit", authors="Tolkien")
    assert added.status_code == 303
    page = sam.get(added.headers["Location"], follow_redirects=True)
    assert "Added “Hobit”." in text(page) and "by Sam" in text(page)

    found = sam.get("/?kind=book&q=tolkien")
    assert titles(found) == ["Hobit"]

    edited = post(sam, csrf_token, f"/media/{media_id(added)}/edit", form_page=f"/media/{media_id(added)}/edit",
                  title="The Hobbit", authors="J. R. R. Tolkien", description="")
    assert edited.status_code == 303
    shown = text(sam.get(f"/media/{media_id(added)}"))
    assert "The Hobbit" in shown and "Earlier values" in shown and "Hobit" in shown
    assert "Details edited" in shown

    back = post(sam, csrf_token, f"/media/{media_id(added)}/fields/title/revert", form_page=f"/media/{media_id(added)}")
    assert back.status_code == 303
    assert "<h1>Hobit</h1>" in text(sam.get(f"/media/{media_id(added)}"))
    assert titles(sam.get("/?q=hobit")) == ["Hobit"]
    assert titles(sam.get("/?q=hobbit")) == []


def test_every_page_works_with_no_script_and_every_form_that_changes_something_has_its_token(house, csrf_token):
    app, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token))

    for path in ("/", "/add", "/wanted", f"/media/{made}", f"/media/{made}/edit"):
        page = sam.get(path).get_data(as_text=True)
        assert page.count("<script") == 2, path  # the layout's own script and the vendored htmx, which only enhance
        assert page.count('method="post"') == page.count('name="csrf_token"'), path
        assert "http://" not in page.replace("http://www.w3.org", "") and "https://" not in page, path


def test_the_pages_are_closed_to_somebody_who_is_not_signed_in(house):
    app, _ = house
    anonymous = app.test_client()

    for path in ("/", "/add", "/wanted", "/media/1", "/media/1/edit"):
        assert anonymous.get(path).status_code == 303, path
    assert anonymous.post("/add/manual", data={"title": "X"}).status_code in (303, 400)


# --- the library page ------------------------------------------------------------------------------------------------


def test_an_empty_library_says_so_and_offers_to_add(house):
    _, browsers = house

    page = text(browsers["Sam"].get("/"))

    assert "No ebooks here yet" in page and "Find one to add" in page
    assert 'Ebooks<span class="count">0</span>' in page and 'Audiobooks<span class="count">0</span>' in page


def test_books_and_audiobooks_are_separate_tabs_with_their_counts(house):
    app, browsers = house
    seed(app, ("book", "Dune", "Frank Herbert"), ("audiobook", "Dune", "Frank Herbert"),
         ("audiobook", "Emma", "Jane Austen"))

    books, audio = browsers["Sam"].get("/?kind=book"), browsers["Sam"].get("/?kind=audiobook")

    assert titles(books) == ["Dune"] and titles(audio) == ["Dune", "Emma"]
    assert 'Ebooks<span class="count">1</span>' in text(books)
    assert 'Audiobooks<span class="count">2</span>' in text(books)
    assert titles(browsers["Sam"].get("/")) == ["Dune"]  # books are the default tab
    assert titles(browsers["Sam"].get("/?kind=comic")) == ["Dune"]  # a kind that is not one falls back to the default


def test_the_list_sorts_by_title_author_or_series(house):
    app, browsers = house
    ids = seed(app, ("book", "Zebra", "Adams"), ("book", "apple", "Zola"), ("book", "Mango", "Mills"),
               ("book", "Words", "Sanderson"), ("book", "Kings", "Sanderson"))
    with app.app_context(), session_scope(app) as session:
        series_service.link(session, SAM, ids[3], "Stormlight", position=2)
        series_service.link(session, SAM, ids[4], "Stormlight", position=1)
    sam = browsers["Sam"]

    assert titles(sam.get("/?sort=title")) == ["apple", "Kings", "Mango", "Words", "Zebra"]
    assert titles(sam.get("/?sort=author")) == ["Zebra", "Mango", "Kings", "Words", "apple"]
    assert titles(sam.get("/?sort=series")) == ["Kings", "Words", "apple", "Mango", "Zebra"]
    assert titles(sam.get("/?sort=nonsense")) == titles(sam.get("/?sort=title"))
    by_series = text(sam.get("/?sort=series"))
    assert "Stormlight" in by_series and "Stormlight #" not in by_series  # the column holds the name, no place


def test_search_matches_every_word_in_the_title_the_authors_or_the_series_ignoring_case(house):
    app, browsers = house
    ids = seed(app, ("book", "The Way of Kings", "Brandon Sanderson"), ("book", "Elantris", "Brandon Sanderson"),
               ("book", "Dune", "Frank Herbert"))
    with app.app_context(), session_scope(app) as session:
        series_service.link(session, SAM, ids[0], "Stormlight Archive")
    sam = browsers["Sam"]

    assert titles(sam.get("/?q=BRANDON")) == ["Elantris", "The Way of Kings"]
    assert titles(sam.get("/?q=brandon+kings")) == ["The Way of Kings"]
    assert titles(sam.get("/?q=stormlight")) == ["The Way of Kings"]
    assert titles(sam.get("/?q=nothing+like+this")) == []
    assert "Nothing matches “nothing like this”" in text(sam.get("/?q=nothing+like+this"))


def test_what_is_typed_in_the_search_is_text_not_a_pattern(house):
    app, browsers = house
    seed(app, ("book", "100% Pure", "A"), ("book", "A_B", "A"), ("book", "AxB", "A"), ("book", "Plain", "A"))
    sam = browsers["Sam"]

    assert titles(sam.get("/?q=%25")) == ["100% Pure"]
    assert titles(sam.get("/?q=A_B")) == ["A_B"]
    assert titles(sam.get("/?q=%27%3B+drop+table+media%3B--")) == []
    assert len(titles(sam.get("/"))) == 4
    assert "&lt;script&gt;" in sam.get("/?q=%3Cscript%3E").get_data(as_text=True)  # echoed escaped


def test_the_list_is_paged(house):
    app, browsers = house
    seed(app, *[("book", f"Title {number:03d}", "Author") for number in range(browse.PAGE_SIZE + 5)])
    sam = browsers["Sam"]

    first, second, beyond = sam.get("/"), sam.get("/?page=2"), sam.get("/?page=99")

    assert len(titles(first)) == browse.PAGE_SIZE and titles(second) == [f"Title {n:03d}" for n in range(50, 55)]
    assert "Page 1 of 2" in text(first) and 'rel="next"' in text(first) and 'rel="prev"' not in text(first)
    assert 'rel="prev"' in text(second) and 'rel="next"' not in text(second)
    assert titles(beyond) == titles(second) and titles(sam.get("/?page=abc")) == titles(first)
    assert "page=2" in text(first) and "sort=title" in text(first)


# --- adding ----------------------------------------------------------------------------------------------------------


def test_an_audiobook_with_an_asin_and_a_want_is_added_and_lands_on_the_wanted_list(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]

    added = post(sam, csrf_token, "/add/manual", kind="audiobook", title="Project Hail Mary",
                 authors="Andy Weir; Ray Porter",
                 asin="b08g9prs1k", wanted="on", description="A lone astronaut.")

    page = text(sam.get(added.headers["Location"]))
    assert "Audiobook" in page and '<span class="badge badge-wanted">Wanted</span>' in page and "B08G9PRS1K" in page
    assert "Andy Weir, Ray Porter" in page and "A lone astronaut." in page
    assert page.count("A lone astronaut.") == 1 and "<h2>Description</h2>" not in page
    assert titles(sam.get("/wanted")) == ["Project Hail Mary"]


def test_a_refused_add_draws_the_form_again_with_what_was_typed_and_the_reason(house, csrf_token):
    app, browsers = house
    sam = browsers["Sam"]
    add_book(sam, csrf_token, isbn="0-306-40615-2")

    clash = add_book(sam, csrf_token, title="Another", authors="Someone", isbn="9780306406157")
    typo = add_book(sam, csrf_token, title="Typo", isbn="9780306406158")
    blank = post(sam, csrf_token, "/add/manual", kind="book", title="   ")

    assert clash.status_code == 409 and "already belongs to “The Hobbit”" in text(clash)
    assert 'value="Another"' in text(clash) and 'value="Someone"' in text(clash)
    assert typo.status_code == 400 and "is not a valid ISBN" in text(typo)
    assert blank.status_code == 400 and "title cannot be empty" in text(blank)
    assert titles(sam.get("/")) == ["The Hobbit"]


def test_a_kind_must_be_chosen(house, csrf_token):
    _, browsers = house

    response = post(browsers["Sam"], csrf_token, "/add/manual", kind="", title="X")

    assert response.status_code == 400 and "not a kind of media" in text(response)


def test_a_media_needs_no_root_to_be_added(house, csrf_token):
    app, browsers = house

    assert add_book(browsers["Sam"], csrf_token).status_code == 303  # no root is set in these tests


# --- the media page --------------------------------------------------------------------------------------------------


def test_the_media_page_says_where_each_field_came_from_and_shows_the_history(house, csrf_token):
    _, browsers = house
    made = media_id(add_book(browsers["Sam"], csrf_token))

    page = text(browsers["Ana"].get(f"/media/{made}"))

    assert "Where each field came from" not in page and '<dl class="fields media-fields">' in page
    assert "by Sam, " in page and "UTC" in page
    assert "Added to the library</strong> by Sam" in page and "Not yet checked against a metadata service" in page
    assert "No copy is held" in page and "Not in a series" in page


def test_description_renders_markdown_bold_italic_paragraphs_and_escapes_html(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    raw = "**The apocalypse!**\r\n\r\nThey call it *Dungeon Crawler World*.\n2 * 3 = 6 <script>alert(1)</script>"
    added = post(sam, csrf_token, "/add/manual", kind="book", title="Dungeon Crawler Carl",
                 authors="Matt Dinniman", description=raw)

    html = sam.get(added.headers["Location"]).get_data(as_text=True)

    assert "<p><strong>The apocalypse!</strong></p>" in html
    assert "<em>Dungeon Crawler World</em>" in html
    assert "2 * 3 = 6 &lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html


def test_a_media_that_is_not_there_is_a_404_page_with_the_reason(house):
    _, browsers = house

    for path in ("/media/99", "/media/99/edit"):
        response = browsers["Sam"].get(path)
        assert response.status_code == 404 and "There is no media 99" in text(response)


def test_edit_keeps_every_old_value_and_says_so(house, csrf_token):
    _, browsers = house
    sam, ana = browsers["Sam"], browsers["Ana"]
    made = media_id(add_book(sam, csrf_token, title="Hobit"))
    path = f"/media/{made}/edit"

    post(ana, csrf_token, path, title="The Hobbit", authors="J. R. R. Tolkien; Rayner Unwin", description="Text.")
    post(ana, csrf_token, path, title="The Hobbit, or There and Back Again", authors="J. R. R. Tolkien",
         description="Text.")
    page = text(sam.get(f"/media/{made}"))

    assert "<h1>The Hobbit, or There and Back Again</h1>" in page
    assert "by Ana, " in page
    assert page.count("Details edited</strong> by Ana") == 5  # the first edit changed three fields, the second two
    assert "The Hobbit <small>(by Ana" in page and "Hobit <small>(by Sam" in page


def test_the_edit_form_starts_with_the_current_values_and_a_refused_edit_keeps_what_was_typed(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token, authors="Tolkien; Unwin"))

    form = text(sam.get(f"/media/{made}/edit"))
    refused = post(sam, csrf_token, f"/media/{made}/edit", title=" ", authors="Typed Author", description="Typed text")

    assert 'value="The Hobbit"' in form and "Tolkien\nUnwin" in form
    assert refused.status_code == 400 and "title cannot be empty" in text(refused)
    assert "Typed Author" in text(refused) and "Typed text" in text(refused)
    assert "<h1>The Hobbit</h1>" in text(sam.get(f"/media/{made}"))


def test_wanting_is_a_toggle_and_it_is_in_history(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token))
    path = f"/media/{made}"

    on = post(sam, csrf_token, path + "/wanted", form_page=path, wanted="1")
    assert "Added to the wanted list." in text(sam.get(on.headers["Location"]))
    assert titles(sam.get("/wanted")) == ["The Hobbit"]
    post(sam, csrf_token, path + "/wanted", form_page=path, wanted="0")

    assert titles(sam.get("/wanted")) == [] and "Nothing is wanted" in text(sam.get("/wanted"))
    assert text(sam.get(path)).count("Details edited</strong> by Sam") == 2


def test_reverting_a_field_that_was_never_changed_is_refused_with_the_reason(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token))

    response = post(sam, csrf_token, f"/media/{made}/fields/title/revert", form_page=f"/media/{made}")

    assert "only ever had one value" in text(sam.get(response.headers["Location"]))
    assert "Take title back" not in text(sam.get(f"/media/{made}"))  # the button is only there when there is a before


def test_identifiers_and_series_are_added_from_the_media_page(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    first = media_id(add_book(sam, csrf_token, title="Kings", authors="Sanderson"))
    second = media_id(add_book(sam, csrf_token, title="Words", authors="Sanderson"))

    post(sam, csrf_token, f"/media/{first}/identifiers", form_page=f"/media/{first}", scheme="isbn",
         value="0-306-40615-2")
    assert "ISBN <code>9780306406157</code>" in text(sam.get(f"/media/{first}"))
    clash = post(sam, csrf_token, f"/media/{second}/identifiers", form_page=f"/media/{second}", scheme="isbn",
                 value="9780306406157")
    assert "already belongs to “Kings”" in text(sam.get(clash.headers["Location"]))
    post(sam, csrf_token, f"/media/{first}/series", form_page=f"/media/{first}", name="Stormlight Archive",
         position="1")
    linked = post(sam, csrf_token, f"/media/{second}/series", form_page=f"/media/{second}",
                  name="the stormlight archive", position="2")
    assert "In the series “Stormlight Archive”." in text(sam.get(linked.headers["Location"]))
    bad = post(sam, csrf_token, f"/media/{second}/series", form_page=f"/media/{second}", name="X", position="two")
    assert "must be a number" in text(sam.get(bad.headers["Location"]))
    assert 'Stormlight Archive</a> <span class="place">#2</span>' in text(sam.get(f"/media/{second}"))
    assert "(primary)" in text(sam.get(f"/media/{second}"))
    listing = text(sam.get("/?sort=series"))
    assert "Stormlight Archive" in listing and "Stormlight Archive #" not in listing
    assert titles(sam.get("/?sort=series")) == ["Kings", "Words"]


def test_a_post_without_its_token_is_refused_and_changes_nothing(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token))

    for path, data in (("/add/manual", {"kind": "book", "title": "X"}), (f"/media/{made}/edit", {"title": "Y"}),
                       (f"/media/{made}/wanted", {"wanted": "1"})):
        assert sam.post(path, data=data).status_code == 400, path
    assert titles(sam.get("/")) == ["The Hobbit"] and "<h1>The Hobbit</h1>" in text(sam.get(f"/media/{made}"))


def test_a_title_with_markup_is_shown_as_text(house, csrf_token):
    _, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token, title="<script>alert(1)</script>", authors="<b>Eve</b>"))

    for path in ("/", f"/media/{made}", f"/media/{made}/edit", "/?q=script"):
        raw = sam.get(path).get_data(as_text=True)
        assert "<script>alert(1)" not in raw and "<b>Eve</b>" not in raw, path


def test_a_media_with_many_identifiers_shows_the_first_few_and_folds_the_rest(house, csrf_token):
    """#171: about 70 ISBNs from Open Library made the media page a wall of text."""
    app, browsers = house
    sam = browsers["Sam"]
    made = media_id(add_book(sam, csrf_token))
    with app.app_context(), session_scope(app) as session:
        media_service.add_identifiers(session, SAM, made, [("openlibrary", f"OL{n}W") for n in range(1, 31)])

    page = text(sam.get(f"/media/{made}"))

    assert page.count("<code>") == 30 and "and 25 more" in page
    assert page.index("and 25 more") < page.index("OL30W") and page.index("OL5W") < page.index("and 25 more")
    assert '<details class="more-identifiers">' in page
    few = text(sam.get(f"/media/{media_id(add_book(sam, csrf_token, title='Other'))}"))
    assert "more</summary>" not in few


def test_the_edit_page_sets_narrators_publisher_year_and_language_and_the_page_shows_where_they_came_from(house):
    app, browsers = house
    first = seed(app, ("audiobook", "Dune", "Frank Herbert"))[0]
    sam = browsers["Sam"]
    page = text(sam.get(f"/media/{first}/edit"))
    assert 'name="narrators"' in page and 'name="publisher"' in page and 'name="year"' in page

    token = sam.get(f"/media/{first}/edit").get_data(as_text=True)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', token).group(1)
    done = sam.post(f"/media/{first}/edit", data={
        "csrf_token": csrf, "title": "Dune", "authors": "Frank Herbert", "description": "",
        "narrators": "Scott Brick\nOrlagh Cassidy", "publisher": "Macmillan Audio", "year": "2007",
        "language": "English"})
    assert done.status_code == 303
    shown = text(sam.get(f"/media/{first}"))
    assert "Scott Brick, Orlagh Cassidy" in shown and "Macmillan Audio" in shown and "2007" in shown
    assert "English" in shown and "Take narrators back" in shown

    bad = sam.post(f"/media/{first}/edit", data={
        "csrf_token": csrf, "title": "Dune", "authors": "Frank Herbert", "description": "", "year": "soon"})
    assert "must be a year" in text(bad)
