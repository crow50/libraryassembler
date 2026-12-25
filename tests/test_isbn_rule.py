"""A media keeps only the most relevant ISBN, in the household's order (#171, 25 Dec)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from libraryassembler.database import session_scope
from libraryassembler.ingestion.models import Arrival, Item
from libraryassembler.library import media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import service
from libraryassembler.metadata.providers import Record
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.truth import isbn as rule
from libraryassembler.truth import trust
from libraryassembler.truth.trust import Score

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def isbn(number: int) -> str:
    body = f"978000{number:06d}"
    total = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(body))
    return body + str((10 - total % 10) % 10)


A, B, C, D = (isbn(number) for number in (1, 2, 3, 4))


@pytest.fixture
def session(app):
    with app.app_context(), session_scope(app) as session:
        yield session


def listing(provider, *isbns, extra=()):
    return Record(provider=provider, title="t", identifiers=[*extra, *[("isbn", value) for value in isbns]])


def audiobook(session):
    return media_service.create_media(session, SAM, kind="audiobook", title="t",
                                      identifier_pairs=[("asin", "B000000001")])


def test_a_media_that_has_an_isbn_gets_no_other(session):
    media = media_service.create_media(session, SAM, kind="book", title="t", identifier_pairs=[("isbn", A)])

    assert rule.pick(session, media, [listing("Open Library", B, C, D)]) is None


def test_the_most_trusted_source_picks_and_a_run_can_change_who_that_is(session):
    media = audiobook(session)
    records = [listing("Open Library", A, B), listing("Audnexus", C)]

    assert rule.pick(session, media, records) == C  # Audnexus 0.8 over Open Library 0.7
    trust.record_run(session, Actor.library("scheduler"), through=Through.BACKGROUND, now=NOW,
                     scores={("Open Library", "title"): Score(0.95, 40), ("Audnexus", "title"): Score(0.5, 40)})
    assert rule.pick(session, media, records) == A


def test_when_trust_is_tied_the_files_own_metadata_wins(session):
    media = audiobook(session)
    arrival = Arrival(kind="audiobook", source="upload", origin="/tmp/x", created_at=NOW)
    session.add(arrival)
    session.flush()
    session.add(Item(arrival_id=arrival.id, kind="audiobook", state="organized", label="x", format="m4b",
                     evidence={"source": "mp4", "isbns": [D]}, media_id=media.id, created_at=NOW, updated_at=NOW))
    session.flush()

    # Audnexus and embedded file metadata are both seeded at 0.8
    assert rule.pick(session, media, [listing("Audnexus", C)]) == D


def test_when_still_tied_the_isbn_seen_first_wins_and_nothing_listed_is_nothing(session):
    media = audiobook(session)

    assert rule.pick(session, media, [listing("Audnexus", B, A)]) == B
    assert rule.pick(session, media, [listing("Audnexus")]) is None


def test_a_refresh_keeps_the_providers_own_id_and_one_isbn(session, monkeypatch):
    media = audiobook(session)
    record = listing("Audnexus", A, B, C, extra=[("asin", "B000000001"), ("openlibrary", "OL1W")])
    monkeypatch.setattr(service, "find", lambda *args, **kwargs: service.Lookup([record], from_cache=True))

    service.refresh_media(session, SAM, media.id)

    assert {(item.scheme, item.value) for item in media.identifiers} == {
        ("asin", "B000000001"), ("openlibrary", "OL1W"), ("isbn", A)}


def test_a_book_with_its_isbn_stays_with_that_one_after_a_refresh_that_lists_five(session, monkeypatch):
    media = media_service.create_media(session, SAM, kind="book", title="t", identifier_pairs=[("isbn", A)])
    record = listing("Open Library", A, B, C, D, extra=[("openlibrary", "OL1W")])
    monkeypatch.setattr(service, "find", lambda *args, **kwargs: service.Lookup([record], from_cache=True))

    service.refresh_media(session, SAM, media.id)

    assert {(item.scheme, item.value) for item in media.identifiers} == {("isbn", A), ("openlibrary", "OL1W")}
