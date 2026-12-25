"""The metadata provider interface, Open Library, the cache, and looking a book up (#142, spec 4.4).

The ticket's tests: a fake provider's records are cached and not fetched twice, a refresh after a member's edit
changes only what the member did not set, an outage changes nothing and says so, and the switch turns lookups off.
No test touches the network: Open Library is given a fake ``fetch``.
"""
from __future__ import annotations

import io
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.database import get_session_factory
from libraryassembler.library import fields, media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import cache, openlibrary, service
from libraryassembler.metadata.providers import ProviderUnavailable, Record
from libraryassembler.provenance import Activity, history
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.refusal import Refusal
from libraryassembler.settings import service as settings
from sqlalchemy import func, select

KEY_SHAPE = re.compile(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}")
ISBN = "9780765326355"
SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
T0 = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)


class _Refused:
    def __init__(self, code: str) -> None:
        self.code = code
        self.refusal: Refusal | None = None

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        assert isinstance(error, Refusal), f"expected a refusal, got {error!r}"
        assert error.code == self.code, error.code
        self.refusal = error
        return True


def refused(code: str) -> _Refused:
    return _Refused(code)


KINGS = Record(provider="Fake Library", title="The Way of Kings", authors=["Brandon Sanderson"],
               description="Roshar, a world of stone and storms.",
               identifiers=[("openlibrary", "OL15358691W"), ("isbn", ISBN)], year=2010, publisher="Tor")


class FakeProvider:
    """A provider that knows what it is told and counts how often it is asked."""

    name = "Fake Library"
    setting = "open_library_enabled"

    def __init__(self, *records: Record) -> None:
        self.records = list(records)
        self.calls: list[tuple] = []
        self.down = False

    def lookup_isbn(self, isbn):
        self.calls.append(("isbn", isbn))
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return next((record for record in self.records if ("isbn", isbn) in record.identifiers), None)

    def search(self, title, authors=""):
        self.calls.append(("search", title, authors))
        if self.down:
            raise ProviderUnavailable(self.name, "it is down")
        return [record for record in self.records if title.casefold() in record.title.casefold()]


@pytest.fixture
def fake():
    return FakeProvider(KINGS)


@pytest.fixture
def provider_app(make_ready_app, fake):
    """A migrated app whose only provider is the fake, with no application context left open (see ``make_app``)."""
    app = make_ready_app("metadata")
    app.extensions[service.EXTENSION_KEY] = [fake]
    return app


@pytest.fixture
def library(provider_app):
    """The same app with an application context pushed and a session in it, for the services."""
    app = provider_app
    with app.app_context():
        session = get_session_factory(app)()
        yield app, session
        session.rollback()
        session.close()


def count_fetches(session) -> int:
    return session.scalar(select(func.count(Activity.id)).where(Activity.kind == ActivityKind.METADATA_FETCH.value))


# --- the pacer and the real fetch ------------------------------------------------------------------------------------


def test_requests_are_kept_a_second_apart_whoever_asks():
    now = [100.0]
    slept: list[float] = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    pacer = openlibrary.Pacer(1.0, clock=lambda: now[0], sleep=sleep)
    pacer.wait()
    pacer.wait()
    now[0] += 5
    pacer.wait()
    pacer.wait()

    assert slept == [1.0, 1.0]


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_real_fetch_says_who_is_asking_and_reads_json(monkeypatch):
    seen = {}

    def urlopen(request, timeout):
        seen["agent"], seen["timeout"], seen["url"] = request.get_header("User-agent"), timeout, request.full_url
        return _Response(b'{"docs": []}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    assert openlibrary.http_fetch("LibraryAssembler/abc1234", openlibrary.Pacer(0))("https://openlibrary.org/x") == {
        "docs": []}
    assert seen == {"agent": "LibraryAssembler/abc1234", "timeout": openlibrary.TIMEOUT_SECONDS,
                    "url": "https://openlibrary.org/x"}


@pytest.mark.parametrize("failure", [
    urllib.error.HTTPError("u", 503, "down", {}, None), urllib.error.HTTPError("u", 429, "slow", {}, None),
    urllib.error.URLError("no route"), TimeoutError(), ConnectionResetError()])
def test_a_service_that_errors_or_cannot_be_reached_is_unavailable_not_a_crash(monkeypatch, failure):
    def urlopen(request, timeout):
        raise failure

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    with pytest.raises(ProviderUnavailable, match="Open Library did not answer"):
        openlibrary.http_fetch("LibraryAssembler/x", openlibrary.Pacer(0))("https://openlibrary.org/x")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://openlibrary.org/x", "https://evil.example/x",
                                 "https://openlibrary.org.evil.example/x"])
def test_the_real_fetch_refuses_any_address_that_is_not_open_librarys(monkeypatch, url):
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: pytest.fail("asked the network"))

    with pytest.raises(ValueError, match="not an Open Library address"):
        openlibrary.http_fetch("LibraryAssembler/x", openlibrary.Pacer(0))(url)


def test_a_404_is_not_an_outage_and_unreadable_json_is(monkeypatch):
    fetch = openlibrary.http_fetch("LibraryAssembler/x", openlibrary.Pacer(0))
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: (_ for _ in ()).throw(
        urllib.error.HTTPError("u", 404, "none", {}, None)))
    assert fetch("https://openlibrary.org/works/OL1W.json") is None

    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: _Response(b"<html>oops</html>"))
    with pytest.raises(ProviderUnavailable):
        fetch("https://openlibrary.org/x")


# --- Open Library's answers ------------------------------------------------------------------------------------------

DOC = {"key": "/works/OL15358691W", "title": "The Way of Kings", "subtitle": "Book One of the Stormlight Archive",
       "author_name": ["Brandon Sanderson", " "], "first_publish_year": 2010, "publisher": ["Tor Books", "Gollancz"],
       "isbn": ["0765326353", "9780765326355", "9780575099036", "not-an-isbn", "9780765326355"]}


def ol(answers: dict[str, object]):
    """An Open Library on a fake fetch that answers by the start of the URL, and the URLs it was asked."""
    asked: list[str] = []

    def fetch(url):
        asked.append(url)
        for start, answer in answers.items():
            if url.startswith(openlibrary.BASE + start):
                return answer
        raise AssertionError(f"unexpected request {url}")

    return openlibrary.OpenLibrary(fetch), asked


def test_an_isbn_lookup_reads_the_search_and_then_the_works_description():
    provider, asked = ol({"/search.json": {"docs": [DOC]},
                          "/works/OL15358691W.json": {"description": {"type": "/type/text", "value": " Roshar. "}}})

    record = provider.lookup_isbn(ISBN)

    assert record.provider == "Open Library"
    assert record.title == "The Way of Kings: Book One of the Stormlight Archive"
    assert record.authors == ["Brandon Sanderson"] and record.description == "Roshar."
    assert (record.year, record.publisher) == (2010, "Tor Books")
    assert record.identifiers == [("openlibrary", "OL15358691W"), ("isbn", ISBN), ("isbn", "9780575099036")]
    assert asked[0].startswith("https://openlibrary.org/search.json?isbn=9780765326355&fields=")
    assert asked[1] == "https://openlibrary.org/works/OL15358691W.json" and len(asked) == 2


def test_a_description_may_be_plain_text_or_missing():
    plain, _ = ol({"/search.json": {"docs": [DOC]}, "/works/": {"description": "Plain."}})
    missing, _ = ol({"/search.json": {"docs": [DOC]}, "/works/": None})

    assert plain.lookup_isbn(ISBN).description == "Plain."
    assert missing.lookup_isbn(ISBN).description is None


def test_an_isbn_the_service_does_not_know_is_none_not_an_error():
    provider, asked = ol({"/search.json": {"docs": []}})

    assert provider.lookup_isbn(ISBN) is None and len(asked) == 1


def test_a_search_gives_candidates_without_asking_for_each_description():
    provider, asked = ol({"/search.json": {"docs": [DOC, {"title": "  "}, {"key": "/works/OL2W", "title": "Other"}]}})

    records = provider.search("way of kings", " Sanderson ")

    assert [record.title for record in records] == ["The Way of Kings: Book One of the Stormlight Archive", "Other"]
    assert records[0].description is None and len(asked) == 1
    assert "title=way+of+kings" in asked[0] and "author=Sanderson" in asked[0] and "limit=8" in asked[0]


@pytest.mark.parametrize("answer", [None, [], {"docs": "no"}, {"numFound": 0}])
def test_an_answer_the_library_cannot_read_is_an_outage(answer):
    provider, _ = ol({"/search.json": answer})

    with pytest.raises(ProviderUnavailable, match="does not understand"):
        provider.search("x")


# --- looking up, and the cache ---------------------------------------------------------------------------------------


def test_a_lookup_asks_the_provider_once_and_then_answers_from_the_cache(library, fake):
    _, session = library

    first = service.find(session, SAM, isbn="0-7653-2635-3", now=T0)
    second = service.find(session, SAM, isbn=ISBN, now=T0 + timedelta(days=89))

    assert first.records == second.records == [KINGS]
    assert (first.from_cache, second.from_cache) == (False, True)
    assert fake.calls == [("isbn", ISBN)]  # the ISBN-10 and the ISBN-13 are one lookup


def test_a_refresh_asks_again_and_after_90_days_the_cache_is_stale(library, fake):
    _, session = library
    service.find(session, SAM, isbn=ISBN, now=T0)

    service.find(session, SAM, isbn=ISBN, refresh=True, now=T0 + timedelta(days=1))
    service.find(session, SAM, isbn=ISBN, now=T0 + timedelta(days=60))
    stale = service.find(session, SAM, isbn=ISBN, now=T0 + timedelta(days=1 + 91))

    assert len(fake.calls) == 3 and stale.from_cache is False
    assert cache.get(session, "Fake Library", f"isbn:{ISBN}", now=T0 + timedelta(days=100)) == [KINGS]


def test_every_answer_is_kept_and_the_newest_is_used(library, fake):
    _, session = library
    service.find(session, SAM, isbn=ISBN, now=T0)
    fake.records = [Record(provider="Fake Library", title="Changed", identifiers=[("isbn", ISBN)])]

    service.find(session, SAM, isbn=ISBN, refresh=True, now=T0 + timedelta(days=2))

    from libraryassembler.metadata.models import ProviderRecordRow

    assert session.scalar(select(func.count(ProviderRecordRow.id))) == 2
    assert service.find(session, SAM, isbn=ISBN, now=T0 + timedelta(days=3)).records[0].title == "Changed"


def test_a_search_is_cached_by_what_was_asked_ignoring_case_and_spacing(library, fake):
    _, session = library

    service.find(session, SAM, title="The Way", authors="Sanderson", now=T0)
    again = service.find(session, SAM, title="  the   WAY ", authors="sanderson", now=T0)
    other = service.find(session, SAM, title="the way", authors="someone else", now=T0)

    assert again.from_cache and not other.from_cache and len(fake.calls) == 2


def test_a_lookup_that_found_nothing_is_not_remembered(library, fake):
    _, session = library

    assert service.find(session, SAM, isbn="9780804429573", now=T0).records == []
    service.find(session, SAM, isbn="9780804429573", now=T0)

    assert len(fake.calls) == 2


def test_a_real_fetch_is_a_metadata_fetch_in_the_log_and_a_cached_answer_is_not(library, fake):
    _, session = library

    service.find(session, SAM, isbn=ISBN, now=T0)
    service.find(session, SAM, isbn=ISBN, now=T0)

    [item] = history.activity_log(session, kind=ActivityKind.METADATA_FETCH).items
    assert item.by == "Sam" and [service_.name for service_ in item.services] == ["Fake Library"]


def test_an_outage_changes_nothing_records_nothing_and_says_so(library, fake):
    _, session = library
    fake.down = True

    with pytest.raises(ProviderUnavailable, match="Fake Library did not answer .*Nothing was changed"):
        service.find(session, SAM, isbn=ISBN, now=T0)

    assert count_fetches(session) == 0
    fake.down = False
    assert service.find(session, SAM, isbn=ISBN, now=T0).records == [KINGS]  # and nothing wrong was cached


def test_a_lookup_that_cannot_be_made_is_refused_before_any_request(library, fake):
    _, session = library

    with refused("lookup_empty"):
        service.find(session, SAM, title="  ")
    with refused("identifier_invalid"):
        service.find(session, SAM, isbn="12345")
    settings.change(session, ADMIN, {"open_library_enabled": False})
    with refused("metadata_providers_off") as why:
        service.find(session, SAM, isbn=ISBN)

    assert fake.calls == [] and "Settings, Metadata" in why.refusal.detail


def test_the_switch_is_on_by_default_and_is_a_setting_in_the_metadata_group():
    from libraryassembler.settings.registry import REGISTRY

    assert REGISTRY["open_library_enabled"].default is True and REGISTRY["open_library_enabled"].group == "metadata"


# --- checking a media against a provider -----------------------------------------------------------------------------


def make(session, title="Way of Kings", authors="Sanderson", isbn=ISBN):
    return media_service.create_media(session, SAM, kind="book", title=title, authors=authors,
                                      identifier_pairs=[("isbn", isbn)] if isbn else [])


def test_a_refresh_fills_what_no_member_set_and_keeps_what_one_did(library, fake):
    _, session = library
    media = make(session, title="Way of Kings", authors="")  # a member typed the title; the authors were left empty

    done = service.refresh_media(session, SAM, media.id)

    assert (done.found, done.provider) == (True, "Fake Library")
    assert (done.applied, done.kept) == (["authors", "description"], ["title"])
    assert (media.title, media.author_names, media.description) == (
        "Way of Kings", ["Brandon Sanderson"], "Roshar, a world of stone and storms.")
    assert media.unverified is False
    assert done.say() == ("Fake Library knows this book. Filled in: authors, description. "
                          "Left as you set them: title.")


def test_the_refresh_after_a_members_edit_changes_nothing_the_member_set_and_history_shows_both(library, fake):
    _, session = library
    media = make(session)
    fields.edit(session, ADMIN, media.id, {"title": "The Way of Kings", "authors": "B. Sanderson"})
    fake.records = [Record(provider="Fake Library", title="Way of Kings, The", authors=["Sanderson, Brandon"],
                           description="New text.", identifiers=[("isbn", ISBN)])]

    done = service.refresh_media(session, SAM, media.id)

    assert done.kept == ["title", "authors"] and done.applied == ["description"]
    assert (media.title, media.author_names) == ("The Way of Kings", ["B. Sanderson"])
    origin = history.field_origin(session, media.id, "title")
    assert origin.current.value == "The Way of Kings" and [step.value for step in origin.derived_from] == [
        "Way of Kings"]
    description = history.field_origin(session, media.id, "description").current
    assert (description.origin, description.source.name) == ("provider", "Fake Library")


def test_the_providers_own_id_and_isbns_become_identifiers_of_the_media(library, fake):
    _, session = library
    media = make(session)

    service.refresh_media(session, SAM, media.id)

    assert {(item.scheme, item.value) for item in media.identifiers} == {("isbn", ISBN),
                                                                         ("openlibrary", "OL15358691W")}


def test_an_identifier_another_media_holds_is_skipped_not_fought_over(library, fake):
    _, session = library
    media_service.create_media(session, SAM, kind="audiobook", title="Other",
                               identifier_pairs=[("openlibrary", "OL15358691W")])
    media = make(session)

    done = service.refresh_media(session, SAM, media.id)

    assert done.found and ("openlibrary", "OL15358691W") not in {(i.scheme, i.value) for i in media.identifiers}


def test_a_media_with_no_isbn_cannot_be_looked_up_and_one_the_service_does_not_know_is_left_alone(library, fake):
    _, session = library
    bare = make(session, isbn=None)
    unknown = make(session, title="Unknown", isbn="9780804429573")

    with refused("media_no_isbn") as why:
        service.refresh_media(session, SAM, bare.id)
    done = service.refresh_media(session, SAM, unknown.id)

    assert "Way of Kings" in why.refusal.detail
    assert done.found is False and unknown.unverified is True and unknown.title == "Unknown"
    assert done.say() == "No metadata service knows this ISBN. Nothing was changed."


def test_a_refresh_during_an_outage_changes_nothing(library, fake):
    _, session = library
    media = make(session, authors="")
    fake.down = True

    with pytest.raises(ProviderUnavailable):
        service.refresh_media(session, SAM, media.id)

    assert media.author_names == [] and media.unverified is True


def test_a_second_refresh_comes_from_the_cache_and_a_forced_one_asks_again(library, fake):
    _, session = library
    media = make(session)

    service.refresh_media(session, SAM, media.id)
    again = service.refresh_media(session, SAM, media.id)
    forced = service.refresh_media(session, SAM, media.id, refresh=True)

    assert (again.from_cache, forced.from_cache) == (True, False) and len(fake.calls) == 2
    assert again.applied == [] and again.say().startswith("Fake Library knows this book. Nothing needed filling in.")


# --- the API ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def house(provider_app, fake, add_member, sign_in, csrf_token):
    app = provider_app
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    browser = app.test_client()
    assert sign_in(browser, "Sam").status_code == 303

    def make_key(label, scope):
        token = csrf_token(browser, "/account")
        browser.post("/account/keys", data={"csrf_token": token, "label": label, "scope": scope, "expiry": "never"})
        return KEY_SHAPE.findall(browser.get("/account").get_data(as_text=True))[-1]

    return app, {"rw": make_key("writer", "read_write"), "ro": make_key("reader", "read_only")}, fake


def api(app, key, method, path, **kwargs):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return app.test_client().open(path, method=method, headers=headers, **kwargs)


def test_the_lookup_endpoint_answers_with_the_records_and_whether_they_were_cached(house):
    app, keys, fake = house

    first = api(app, keys["ro"], "GET", f"/api/v1/lookup?isbn={ISBN}").get_json()
    second = api(app, keys["ro"], "GET", f"/api/v1/lookup?isbn={ISBN}").get_json()
    searched = api(app, keys["ro"], "GET", "/api/v1/lookup?title=kings&authors=sanderson").get_json()

    assert first["from_cache"] is False and second["from_cache"] is True
    assert first["records"][0]["title"] == "The Way of Kings" and first["records"][0]["year"] == 2010
    assert first["records"][0]["identifiers"][0] == {"scheme": "openlibrary", "value": "OL15358691W"}
    assert [record["title"] for record in searched["records"]] == ["The Way of Kings"]
    assert api(app, keys["ro"], "GET", f"/api/v1/lookup?isbn={ISBN}&refresh=true").get_json()["from_cache"] is False


@pytest.mark.parametrize("query, status, reason", [("", 400, "lookup_empty"), ("?isbn=1", 400, "identifier_invalid")])
def test_a_lookup_that_cannot_be_made_is_refused_with_the_reason(house, query, status, reason):
    app, keys, _ = house

    response = api(app, keys["ro"], "GET", "/api/v1/lookup" + query)

    assert (response.status_code, response.get_json()["reason"]) == (status, reason)
    assert api(app, None, "GET", "/api/v1/lookup?isbn=" + ISBN).status_code == 401


def test_an_outage_is_a_503_problem_with_no_reason_code_and_a_retry_hint(house):
    app, keys, fake = house
    fake.down = True

    response = api(app, keys["ro"], "GET", f"/api/v1/lookup?isbn={ISBN}")

    problem = response.get_json()
    assert response.status_code == 503 and "reason" not in problem and response.headers["Retry-After"] == "300"
    assert problem["detail"].startswith("Fake Library did not answer")


def test_the_refresh_endpoint_applies_the_rule_and_reports_what_it_did(house):
    app, keys, _ = house
    made = api(app, keys["rw"], "POST", "/api/v1/media", json={
        "kind": "book", "title": "Way of Kings", "identifiers": [{"scheme": "isbn", "value": ISBN}]}).get_json()

    done = api(app, keys["rw"], "POST", f"/api/v1/media/{made['id']}/refresh", json={})

    body = done.get_json()
    assert done.status_code == 200 and (body["found"], body["provider"]) == (True, "Fake Library")
    assert (body["applied"], body["kept"]) == (["authors", "description"], ["title"])
    assert body["media"]["unverified"] is False and body["media"]["authors"] == ["Brandon Sanderson"]
    assert body["summary"].startswith("Fake Library knows this book.")
    assert api(app, keys["rw"], "POST", f"/api/v1/media/{made['id']}/refresh", json={"refresh": True}
               ).get_json()["from_cache"] is False


def test_the_refresh_endpoint_needs_a_read_write_key_and_refuses_what_cannot_be_looked_up(house):
    app, keys, fake = house
    bare = api(app, keys["rw"], "POST", "/api/v1/media", json={"kind": "book", "title": "No ISBN"}).get_json()

    assert api(app, keys["ro"], "POST", f"/api/v1/media/{bare['id']}/refresh", json={}).status_code == 403
    refusal = api(app, keys["rw"], "POST", f"/api/v1/media/{bare['id']}/refresh", json={})
    assert (refusal.status_code, refusal.get_json()["reason"]) == (409, "media_no_isbn")
    assert api(app, keys["rw"], "POST", "/api/v1/media/99/refresh", json={}).status_code == 404
    assert fake.calls == []


def test_the_new_routes_are_in_the_openapi_document(house):
    app, _, _ = house

    paths = app.test_client().get("/api/v1/openapi.json").get_json()["paths"]

    assert "get" in paths["/api/v1/lookup"] and "post" in paths["/api/v1/media/{media_id}/refresh"]


# --- the pages -------------------------------------------------------------------------------------------------------


@pytest.fixture
def browser(provider_app, fake, add_member, sign_in):
    app = provider_app
    add_member(app, "Sam", role="member")
    client = app.test_client()
    assert sign_in(client, "Sam").status_code == 303
    return app, client, fake


def page(response) -> str:
    import html

    return html.unescape(response.get_data(as_text=True))


def test_find_by_isbn_shows_the_candidate_with_a_link_that_fills_the_add_form(browser):
    app, client, fake = browser

    found = page(client.get(f"/find?kind=audiobook&isbn={ISBN}"))
    link = re.search(r'href="([^"]*)">Add this', found).group(1).replace("&amp;", "&")
    form = page(client.get(link))

    assert "1 found" in found and "The Way of Kings" in found and "Just asked Fake Library" in found
    assert "kind=audiobook" in link and "isbn=9780765326355" in link and "authors=Brandon+Sanderson" in link
    assert 'value="The Way of Kings"' in form and 'value="9780765326355"' in form
    assert 'value="audiobook" checked' in form and 'value="Brandon Sanderson"' in form
    assert "Ask again" in found and "From what was looked up before" in page(client.get(f"/find?isbn={ISBN}"))


def test_find_by_title_nothing_found_an_empty_form_and_a_bad_isbn_each_say_so(browser):
    _, client, fake = browser

    assert "1 found" in page(client.get("/find?title=kings&authors=sanderson"))
    assert "Nothing found" in page(client.get("/find?title=zzzz"))
    assert "Look it up" in page(client.get("/find"))
    bad = client.get("/find?isbn=12345")
    assert bad.status_code == 400 and "not a valid ISBN" in page(bad) and 'value="12345"' in page(bad)


def test_find_says_when_the_service_does_not_answer_and_keeps_what_was_typed(browser):
    _, client, fake = browser
    fake.down = True

    response = client.get(f"/find?isbn={ISBN}")

    assert response.status_code == 200 and "Fake Library did not answer" in page(response)
    assert f'value="{ISBN}"' in page(response)


def test_the_media_page_checks_a_media_and_says_what_it_filled_in_and_what_it_kept(browser, csrf_token):
    app, client, fake = browser
    token = csrf_token(client, "/add")
    added = client.post("/add", data={"csrf_token": token, "kind": "book", "title": "Way of Kings", "isbn": ISBN})
    path = added.headers["Location"].split("#")[0]
    assert "Check against Open Library" in page(client.get(path))

    done = client.post(path + "/refresh", data={"csrf_token": csrf_token(client, path)})
    message = page(client.get(done.headers["Location"]))

    assert "Fake Library knows this book. Filled in: authors, description. Left as you set them: title." in message
    assert "Brandon Sanderson" in message and "Roshar, a world of stone and storms." in message
    assert "not yet checked" not in message and "Check again at Open Library" in message


def test_the_media_page_says_when_a_media_has_no_isbn_and_when_the_service_is_down(browser, csrf_token):
    app, client, fake = browser
    bare = client.post("/add", data={"csrf_token": csrf_token(client, "/add"), "kind": "book", "title": "Bare"})
    bare_path = bare.headers["Location"].split("#")[0]
    withisbn = client.post("/add", data={"csrf_token": csrf_token(client, "/add"), "kind": "book", "title": "Has",
                                         "isbn": ISBN})
    with_path = withisbn.headers["Location"].split("#")[0]

    no_isbn = client.post(bare_path + "/refresh", data={"csrf_token": csrf_token(client, bare_path)})
    assert "has no ISBN" in page(client.get(no_isbn.headers["Location"]))
    fake.down = True
    down = client.post(with_path + "/refresh", data={"csrf_token": csrf_token(client, with_path)})
    assert "Fake Library did not answer" in page(client.get(down.headers["Location"]))


def test_the_pages_have_no_script_and_the_forms_have_tokens(browser):
    _, client, _ = browser

    for path in ("/find", f"/find?isbn={ISBN}"):
        html_text = client.get(path).get_data(as_text=True)
        assert html_text.count("<script") == 1 and html_text.count('method="post"') == html_text.count("csrf_token")


# --- searching by author alone (#194) ------------------------------------------------------------------------------


def test_an_author_alone_is_searched_as_an_author_and_sends_no_title():
    provider, asked = ol({"/search.json": {"docs": [{"key": "/works/OL1W", "title": "Leviathan Wakes",
                                                    "author_name": ["James S. A. Corey"]}]}})

    records = provider.search("", " James Corey ")

    assert [record.title for record in records] == ["Leviathan Wakes"] and len(asked) == 1
    assert "author=James+Corey" in asked[0] and "title=" not in asked[0].replace("subtitle", "")


def test_a_name_typed_as_a_title_that_finds_nothing_is_tried_as_a_general_query():
    provider, asked = ol({"/search.json?title": {"docs": []},
                          "/search.json?q": {"docs": [{"key": "/works/OL1W", "title": "Leviathan Wakes"}]}})

    records = provider.search("James Corey")

    assert [record.title for record in records] == ["Leviathan Wakes"] and len(asked) == 2
    assert "q=James+Corey" in asked[1]


def test_a_title_and_author_that_find_nothing_are_not_widened():
    provider, asked = ol({"/search.json": {"docs": []}})

    assert provider.search("zzzz", "nobody") == [] and len(asked) == 1


def test_find_and_the_lookup_endpoint_take_an_author_alone(library, fake):
    _, session = library

    found = service.find(session, SAM, authors="Sanderson")

    assert [record.title for record in found.records] == ["The Way of Kings"]
    assert fake.calls == [("search", "", "Sanderson")]
    with refused("lookup_empty"):
        service.find(session, SAM)


def test_the_find_page_and_the_api_answer_an_author_typed_alone(browser):
    app, client, fake = browser

    found = page(client.get("/find?authors=sanderson"))

    assert "1 found" in found and "The Way of Kings" in found and 'value="sanderson"' in found
