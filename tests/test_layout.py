"""The base layout every page extends: the menu, admin-only entries, and flash messages (spec section 5, ADR 0005).

The pages are server-rendered, so these tests read the HTML the server sends, which is all a browser with
JavaScript switched off gets.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser

import pytest
from flask import url_for
from libraryassembler import asgi, ui
from libraryassembler.database import init_db
from libraryassembler.members import Member, sessions, web
from starlette.testclient import TestClient


class Page(HTMLParser):
    """The parts of a page these tests look at: the menu, the flash messages and the scripts."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.menu: list[tuple[str, str, bool]] = []  # label, href, current
        self.flashes: list[tuple[str, str, str]] = []  # category, role, text
        self.scripts: list[dict] = []
        self.inline_event_handlers: list[str] = []
        self.main_text = ""
        self._stack: list[str] = []
        self._link: tuple[str, bool] | None = None
        self._flash: tuple[str, str] | None = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self._stack.append(tag)
        for name in attributes:
            if name.startswith("on"):
                self.inline_event_handlers.append(f"<{tag} {name}>")
        if tag == "script":
            self.scripts.append(attributes)
        if tag == "a" and "menu-link" in (attributes.get("class") or "").split():
            self._link = (attributes.get("href", ""), attributes.get("aria-current") == "page")
        if tag == "p" and "flash" in (attributes.get("class") or "").split():
            category = next(c.removeprefix("flash-") for c in attributes["class"].split() if c.startswith("flash-"))
            self._flash = (category, attributes.get("role", ""))
            self.flash_text = ""

    def handle_endtag(self, tag):
        if tag == "a":
            self._link = None
        if tag == "p" and self._flash:
            self.flashes.append((*self._flash, self.flash_text))
            self._flash = None
        while self._stack and self._stack.pop() != tag:
            pass

    def handle_data(self, data):
        if self._link is not None:
            href, current = self._link
            self.menu.append((data.strip(), href, current))
        if self._flash:
            self.flash_text += data
        if "main" in self._stack:
            self.main_text += data


def page_of(response) -> Page:
    """The page in a Flask test response or a Starlette one."""
    return Page(response.get_data(as_text=True) if hasattr(response, "get_data") else response.text)


@pytest.fixture
def client(ready_app, add_member, sign_in):
    """The pages here are for somebody signed in, a plain member: the menu then has no admin-only entry."""
    add_member(ready_app, "Sam", role="member")
    client = ready_app.test_client()
    assert sign_in(client, "Sam").status_code == 303
    return client


@pytest.fixture
def form_app(make_app, monkeypatch):
    """An app with throwaway form posts that redirect with a message, as every state change will.

    Whoever asks is taken to be signed in, and the throwaway posts carry no form token: signing in and the form token
    have their own tests (``test_sign_in``), and these are about what the layout does with a message.
    """
    app = make_app("layout")
    with app.app_context():
        init_db()  # the home page asks the database whether each kind is set up
    member = Member(id=1, name="Ana", name_key="ana", role="admin", password_hash="x", session_counter=0,
                    created_at=datetime.now(timezone.utc))
    monkeypatch.setattr(sessions, "load", lambda db, now=None: member)

    throwaway = web.token_exempt

    @app.post("/_test/save")
    @throwaway
    def save():
        return ui.redirect_with_flash(url_for("home.index"), "Saved the change.")

    @app.post("/_test/refuse")
    @throwaway
    def refuse():
        return ui.redirect_with_flash(url_for("home.index"), "The release is on the blocklist.", ui.REFUSAL)

    @app.post("/_test/both")
    @throwaway
    def both():
        ui.flash("First.", ui.CONFIRMATION)
        return ui.redirect_with_flash(url_for("home.index"), "Second.", ui.REFUSAL)

    @app.post("/_test/markup")
    @throwaway
    def markup():
        return ui.redirect_with_flash(url_for("home.index"), "<script>alert(1)</script> & <b>bold</b>")

    return app


# --- the menu -----------------------------------------------------------------------------------------------------


def test_the_menu_lists_every_page_of_the_spec_in_order(client):
    page = page_of(client.get("/"))

    assert [label for label, _, _ in page.menu] == ["Library", "Wanted", "Add", "Activity", "Review", "Follows"]


def test_the_menu_links_each_page_from_the_application_root(client):
    page = page_of(client.get("/"))

    assert [href for _, href, _ in page.menu] == ["/", "/wanted", "/add", "/activity", "/review", "/follows"]


def test_the_page_you_are_on_is_marked_in_the_menu(client):
    page = page_of(client.get("/"))

    assert [label for label, _, current in page.menu if current] == ["Library"]


def test_settings_is_hidden_from_everyone_until_members_exist(client):
    html = client.get("/").get_data(as_text=True)

    assert "Settings" not in html
    assert "/settings" not in html


def test_settings_appears_behind_the_one_role_check(client, monkeypatch):
    monkeypatch.setattr(ui, "is_admin", lambda: True)

    page = page_of(client.get("/"))

    assert [label for label, _, _ in page.menu][-1] == "Settings"
    assert page.menu[-1][1] == "/settings"


def test_an_admin_only_entry_is_left_out_not_greyed_out(client):
    html = client.get("/").get_data(as_text=True)

    assert "disabled" not in html
    assert "aria-disabled" not in html


def test_every_admin_only_entry_sits_behind_the_one_check(monkeypatch):
    monkeypatch.setattr(ui, "is_admin", lambda: False)
    hidden = [item.label for item in ui.MENU if item.admin_only]

    assert hidden == ["Settings"]
    assert all(item.label not in hidden for item in ui.visible_menu())


def test_the_menu_links_carry_the_base_urls_sub_path(form_app):
    client = TestClient(asgi.compose(form_app, base_path="/library"))

    page = page_of(client.get("/library/"))

    assert [href for _, href, _ in page.menu][:3] == ["/library/", "/library/wanted", "/library/add"]


# --- the landing page is on the layout ----------------------------------------------------------------------------


def test_the_landing_page_extends_the_layout(client):
    response = client.get("/")
    html = response.get_data(as_text=True)
    page = Page(html)

    assert response.status_code == 200
    assert "<nav" in html
    assert 'id="content"' in html
    assert "Your library" in page.main_text
    assert re.search(r"<title>Library · LibraryAssembler</title>", html)


def test_the_layout_names_the_application_in_the_menu(client):
    assert "LibraryAssembler" in client.get("/").get_data(as_text=True).split("</nav>")[0]


# --- no JavaScript ------------------------------------------------------------------------------------------------


def test_a_page_rendered_with_no_javascript_has_the_menu_and_the_content(client):
    # The server sends the whole page; a browser that runs no script gets exactly this.
    page = page_of(client.get("/"))

    assert len(page.menu) == 6
    assert "Your library" in page.main_text


def test_the_only_scripts_are_the_layouts_own_and_the_vendored_htmx_loaded_deferred(client):
    page = page_of(client.get("/"))

    assert [script["src"] for script in page.scripts] == ["/static/layout.js", "/static/vendor/htmx/htmx.min.js"]
    layout, htmx = page.scripts
    assert "defer" not in layout  # it marks the page as having script before the first paint (no open-menu flash)
    assert "defer" in htmx
    assert "async" not in layout and "async" not in htmx


def test_the_menu_hides_a_page_that_is_not_built_and_shows_it_once_it_is():
    """A page in the menu's list that is not built is left out of the menu until it is. Review was the last (#262)."""
    assert [item.label for item in ui.MENU if not item.built] == []
    assert "Review" in [item.label for item in ui.MENU if item.built]


def test_a_page_that_is_built_is_not_hidden(make_app):
    """When the Review screen exists, the flag has to be flipped: a route at /review and a hidden link fail together."""
    app = make_app("menu-built")
    routes = {rule.rule for rule in app.url_map.iter_rules()}
    for item in ui.MENU:
        if item.path in routes:
            assert item.built, f"{item.label} has a page at {item.path} but is still hidden from the menu"


def test_nothing_in_the_page_runs_script_inline_or_depends_on_it(client):
    html = client.get("/").get_data(as_text=True)
    page = Page(html)

    assert page.inline_event_handlers == []
    assert "javascript:" not in html.lower()
    assert "<noscript" not in html.lower()  # nothing is hidden or revealed by script, so nothing needs a fallback


def test_the_vendored_script_and_styles_the_layout_names_are_served(client):
    for path in ("/static/vendor/htmx/htmx.min.js", "/static/vendor/pico/pico.min.css", "/static/app.css"):
        assert client.get(path).status_code == 200, path


# --- flash messages -----------------------------------------------------------------------------------------------


def test_a_form_post_then_its_redirect_shows_the_message_on_the_next_page(form_app):
    client = form_app.test_client()

    response = client.post("/_test/save", follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/"
    assert page_of(response).flashes == [("confirmation", "status", "Saved the change.")]


def test_the_redirect_is_a_see_other_that_points_at_the_flash_area(form_app):
    response = form_app.test_client().post("/_test/save")

    assert response.status_code == 303
    assert response.headers["Location"].endswith("/#flash")


def test_the_flash_area_the_anchor_points_at_exists_in_the_page(form_app):
    html = form_app.test_client().post("/_test/save", follow_redirects=True).get_data(as_text=True)

    assert 'id="flash"' in html


def test_the_message_comes_before_the_page_content_so_it_is_never_below_the_fold(form_app):
    html = form_app.test_client().post("/_test/save", follow_redirects=True).get_data(as_text=True)

    assert html.index("Saved the change.") < html.index("Your library")


def test_a_refusal_is_announced_as_an_alert(form_app):
    page = page_of(form_app.test_client().post("/_test/refuse", follow_redirects=True))

    assert page.flashes == [("refusal", "alert", "The release is on the blocklist.")]


def test_a_message_is_shown_once_and_gone_on_the_next_visit(form_app):
    client = form_app.test_client()
    client.post("/_test/save", follow_redirects=True)

    assert page_of(client.get("/")).flashes == []


def test_a_page_with_no_message_has_an_empty_flash_area(client):
    page = page_of(client.get("/"))

    assert page.flashes == []


def test_messages_appear_in_the_order_they_were_left(form_app):
    page = page_of(form_app.test_client().post("/_test/both", follow_redirects=True))

    assert [(category, text) for category, _, text in page.flashes] == [
        ("confirmation", "First."),
        ("refusal", "Second."),
    ]


def test_a_message_is_escaped_so_it_cannot_inject_markup(form_app):
    html = form_app.test_client().post("/_test/markup", follow_redirects=True).get_data(as_text=True)

    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;" in html


def test_the_message_survives_the_redirect_under_a_sub_path(form_app):
    client = TestClient(asgi.compose(form_app, base_path="/library"))

    response = client.post("/library/_test/save", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].endswith("/library/#flash")
    followed = client.get(response.headers["location"])

    assert page_of(followed).flashes == [("confirmation", "status", "Saved the change.")]


def test_a_redirect_that_already_names_an_anchor_keeps_it(make_app):
    app = make_app("anchor")

    with app.test_request_context("/"):
        response = ui.redirect_with_flash("/wanted#item-3", "Done.")

    assert response.headers["Location"] == "/wanted#item-3"


def test_a_message_is_a_confirmation_or_a_refusal_and_nothing_else(make_app):
    app = make_app("category")

    with app.test_request_context("/"):
        with pytest.raises(ValueError, match="confirmation or a refusal"):
            ui.redirect_with_flash("/", "Hm.", "warning")
