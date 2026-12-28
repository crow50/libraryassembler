"""The chooser: from kept claims to a chosen value with a recorded reason (#179, ADR 0008, ADR 0003's amendment)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from libraryassembler.database import session_scope
from libraryassembler.ingestion.models import Arrival, Item
from libraryassembler.library import fields
from libraryassembler.library import media as media_service
from libraryassembler.library.models import Copy, Identifier
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import cache
from libraryassembler.metadata.providers import Record
from libraryassembler.provenance import history
from libraryassembler.provenance.models import Activity, Entity, Usage
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.truth import chooser, claims, trust
from libraryassembler.truth.chooser import choose_media
from libraryassembler.truth.trust import Score
from sqlalchemy import select

ISBN = "9780765326355"
ASIN = "B002V0QK4C"
SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)


@pytest.fixture
def session(app):
    with app.app_context(), session_scope(app) as session:
        yield session


def book(session, title="Way of Kings", authors="", kind="book", identifiers=((("isbn", ISBN)),)):
    media = media_service.create_media(session, SAM, kind=kind, title=title, authors=authors,
                                       identifier_pairs=list(identifiers))
    return media


def say(session, provider, key, **record):
    """A provider's kept answer to a lookup."""
    cache.put(session, provider, key, [Record(provider=provider, **{"title": "Way of Kings", **record})])


def chosen(session, media, field):
    value = history.latest_value(session, media.id, field)
    return value.attributes if value is not None else None


def choose_in(session, media, **scores):
    return {choice.field: choice for choice in choose_media(session, media.id)}


def value_choices(session):
    return session.scalars(select(Activity).where(Activity.kind == ActivityKind.VALUE_CHOSEN.value)).all()


# --- two providers that disagree ---------------------------------------------------------------------------------


def test_two_providers_that_disagree_give_a_chosen_value_with_a_recorded_reason(session):
    media = book(session, title="Way of Kings", identifiers=[("isbn", ISBN), ("asin", ASIN)])
    media.authors = ""
    say(session, "Open Library", f"isbn:{ISBN}", authors=["Brandon Sanderson"])
    say(session, "Audnexus", f"asin:{ASIN}", authors=["Brendan Sandersen"])  # Audnexus (0.8) is trusted over OL (0.7)

    done = choose_in(session, media)

    assert done["authors"].status == chooser.APPLIED and media.author_names == ["Brendan Sandersen"]
    attributes = chosen(session, media, "authors")
    assert attributes["chosen"] and attributes["sources"] == ["Audnexus"] and attributes["disputed"] in (True, False)
    assert attributes["runner_up"]["sources"] == ["Open Library"]
    assert attributes["runner_up"]["value"] == ["Brandon Sanderson"]
    assert len(attributes["supported_by"]) == 1 and attributes["supported_by"][0].startswith("provider_record:")
    # the record named is the one Audnexus gave, and it is still there to read
    entity = history.latest_value(session, media.id, "authors")
    activity = entity.generated_by
    assert activity.kind == "value_chosen" and activity.through == "background"
    names = {(a.agent.kind, a.agent.name, a.role) for a in activity.associations}
    assert ("library", "truth discovery", "responsible") in names and ("service", "Audnexus", "service") in names
    assert [a.name for a in entity.attributed_to] == ["Audnexus"]
    assert history.field_origin(session, media.id, "authors").current.source.name == "Audnexus"


def test_a_close_contest_is_stored_as_disputed_with_the_alternatives_and_keeps_the_value(session):
    media = _library_made(session, title="Dune", isbn="9780441172719")
    session.add(Identifier(media_id=media.id, scheme="asin", value="B000SEIBB8", created_at=NOW))
    session.flush()
    _item(session, media, title="Dune")  # the file says Dune, Audnexus says Dune Messiah: equally trusted, 0.8 each
    say(session, "Audnexus", "asin:B000SEIBB8", title="Dune Messiah")

    done = choose_in(session, media)

    assert done["title"].status == chooser.UNCHANGED and done["title"].disputed is True and media.title == "Dune"
    attributes = chosen(session, media, "title")
    assert attributes["disputed"] is True and attributes["value"] == "Dune"
    assert attributes["sources"] == ["Embedded file metadata"]
    assert attributes["runner_up"]["value"] == "Dune Messiah" and attributes["runner_up"]["sources"] == ["Audnexus"]
    assert attributes["supported_by"][0].startswith("item:")


def test_a_member_typed_title_is_not_contested_even_when_the_providers_disagree(session):
    media = book(session, title="Way of Kings", identifiers=[("isbn", ISBN), ("asin", ASIN)])
    say(session, "Audnexus", f"asin:{ASIN}", title="Wizards First Rule")
    say(session, "Open Library", f"isbn:{ISBN}", title="Way of Kings")

    assert choose_in(session, media)["title"].status == chooser.KEPT and media.title == "Way of Kings"
    assert not (chosen(session, media, "title") or {}).get("chosen")


def _item(session, media, **evidence):
    arrival = Arrival(kind=media.kind, source="upload", origin="/tmp/x", created_at=NOW)
    session.add(arrival)
    session.flush()
    item = Item(arrival_id=arrival.id, kind=media.kind, state="organized", label="x", format="epub",
                evidence={"source": "epub", "authors": ["Frank Herbert"], **evidence}, media_id=media.id,
                created_at=NOW, updated_at=NOW)
    session.add(item)
    session.flush()
    return item


# --- a member's edit is not a vote ------------------------------------------------------------------------------


def test_a_field_a_member_set_is_left_alone_and_nothing_is_recorded(session):
    media = book(session, title="Way of Kings", authors="B. Sanderson")
    say(session, "Open Library", f"isbn:{ISBN}", authors=["Brandon Sanderson"], title="Way of Kings, The")

    done = choose_in(session, media)

    assert done["authors"].status == chooser.KEPT and media.author_names == ["B. Sanderson"]
    assert value_choices(session) == []


def test_a_value_a_member_took_back_is_not_chosen_again(session):
    media = book(session)
    say(session, "Open Library", f"isbn:{ISBN}", authors=["Brandon Sanderson"])
    assert choose_in(session, media)["authors"].status == chooser.APPLIED
    fields.edit(session, SAM, media.id, {"authors": "Someone Else"})
    fields.revert(session, SAM, media.id, "authors")  # takes the member's edit back to the library's choice
    fields.revert(session, SAM, media.id, "authors")  # and the choice itself back to what the media was made with
    assert media.author_names == []

    again = choose_in(session, media)

    assert again["authors"].status == chooser.KEPT and media.author_names == []


# --- nothing changes, nothing is recorded -----------------------------------------------------------------------


def test_a_choice_that_changes_nothing_is_not_recorded_again(session):
    media = book(session)
    say(session, "Open Library", f"isbn:{ISBN}", authors=["Brandon Sanderson"], year=2010,
        narrators=["Michael Kramer"])
    first = choose_in(session, media)
    recorded = len(value_choices(session))
    entities = len(session.scalars(select(Entity).where(Entity.kind == "field_value")).all())

    second = choose_in(session, media)

    assert first["authors"].status == chooser.APPLIED
    assert {choice.status for choice in second.values()} == {chooser.UNCHANGED}
    assert len(value_choices(session)) == recorded
    assert len(session.scalars(select(Entity).where(Entity.kind == "field_value")).all()) == entities


def test_the_fields_with_no_column_are_held_by_their_chosen_value(session):
    media = book(session)
    say(session, "Open Library", f"isbn:{ISBN}", publisher="Tor", year=2010, runtime_seconds=3600,
        narrators=["Michael Kramer", "Kate Reading"])

    done = choose_in(session, media)

    held_alone = ("narrators", "publisher", "year", "runtime_seconds")
    assert [done[name].status for name in held_alone] == [chooser.APPLIED] * 4
    assert chosen(session, media, "year")["value"] == 2010
    assert chosen(session, media, "narrators")["value"] == ["Michael Kramer", "Kate Reading"]
    assert history.field_origin(session, media.id, "publisher").current.value == "Tor"


# --- a changed title or author on filed copies waits ---------------------------------------------------------------


def test_a_waiting_title_is_recorded_once_and_is_not_the_current_value(session):
    media = _library_made(session, title="Wrong Name", isbn="9780441172719")
    session.add(Copy(media_id=media.id, format="epub", folder="Herbert/Wrong Name", state="organized", added_at=NOW))
    session.flush()
    say(session, "Open Library", "isbn:9780441172719", title="Dune")

    first = choose_in(session, media)
    second = choose_in(session, media)

    assert first["title"].status == chooser.WAITING and second["title"].status == chooser.WAITING
    assert media.title == "Wrong Name"
    assert len(value_choices(session)) == 1
    waiting = history.waiting_value(session, media.id, "title")
    assert waiting.attributes["value"] == "Dune" and waiting.attributes["applied"] is False
    current = history.latest_value(session, media.id, "title")
    assert current is None or current.attributes.get("value") != "Dune"


def _library_made(session, title, isbn):
    """A media whose title the library supplied, not a member: made through identification's actor."""
    from libraryassembler.ingestion import identify

    return media_service.create_media(session, identify.library_acting(Through.BACKGROUND), kind="book", title=title,
                                      identifier_pairs=[("isbn", isbn)])


def test_a_library_made_title_is_changed_by_the_winner_when_nothing_is_filed(session):
    media = _library_made(session, title="Wrong Name", isbn="9780441172719")
    say(session, "Open Library", "isbn:9780441172719", title="Dune")

    done = choose_in(session, media)

    assert done["title"].status == chooser.APPLIED and media.title == "Dune"
    assert history.field_origin(session, media.id, "title").derived_from[0].value == "Wrong Name"


# --- descriptions and the claims ---------------------------------------------------------------------------------


def test_a_description_comes_from_the_most_trusted_source_that_has_one(session):
    media = book(session, identifiers=[("isbn", ISBN), ("asin", ASIN)])
    say(session, "Open Library", f"isbn:{ISBN}", description="The Open Library blurb.")
    say(session, "Audnexus", f"asin:{ASIN}", description="The Audnexus summary.")

    done = choose_in(session, media)

    assert done["description"].status == chooser.APPLIED and media.description == "The Audnexus summary."
    attributes = chosen(session, media, "description")
    assert attributes["sources"] == ["Audnexus"] and attributes["disputed"] is False


def test_what_a_file_says_is_a_claim_from_embedded_file_metadata_and_a_files_name_is_not(session):
    media = _library_made(session, title="dune.epub", isbn="9780441172719")
    _item(session, media, title="Dune", publisher="Ace")
    weak = _item(session, media, title="From The Name")
    weak.evidence = {**weak.evidence, "source": "name"}
    session.flush()

    found = claims.collect(session, [media.id])[media.id]

    assert {(c.source, c.field, str(c.value)) for c in found} == {
        ("Embedded file metadata", "title", "Dune"), ("Embedded file metadata", "publisher", "Ace"),
        ("Embedded file metadata", "authors", "['Frank Herbert']")}
    assert all(c.ref.startswith("item:") for c in found)


def test_only_the_newest_answer_of_a_lookup_is_a_claim_and_a_title_search_is_not_about_any_media(session):
    media = book(session)
    say(session, "Open Library", f"isbn:{ISBN}", authors=["Old Name"])
    say(session, "Open Library", f"isbn:{ISBN}", authors=["New Name"])
    say(session, "Open Library", "search:way of kings|sanderson", authors=["Somebody Else"])

    found = claims.collect(session, [media.id])[media.id]

    assert [c.value for c in found if c.field == "authors"] == [["New Name"]]


def test_the_weighing_uses_the_trust_a_run_recorded(session):
    media = _library_made(session, title="x", isbn=ISBN)
    media.authors = ""
    say(session, "Open Library", f"isbn:{ISBN}", authors=["Open Library Author"])
    item = _item(session, media, title="x")
    item.evidence = {**item.evidence, "authors": ["File Author"]}
    session.flush()
    # equal at the seeds' 0.7 against 0.8: the file wins; after a run that trusts Open Library more, it flips
    assert choose_in(session, media)["authors"].sources == ("Embedded file metadata",)
    trust.record_run(session, Actor.library("scheduler"), through=Through.BACKGROUND, now=NOW,
                     scores={("Open Library", "authors"): Score(0.97, 50),
                             ("Embedded file metadata", "authors"): Score(0.4, 50)})

    again = choose_in(session, media)

    assert again["authors"].status == chooser.APPLIED and media.author_names == ["Open Library Author"]
    entity = history.latest_value(session, media.id, "authors")
    used = session.scalars(select(Usage.entity_id).where(Usage.activity_id == entity.generated_by_id)).all()
    weighed = [e for e in session.scalars(select(Entity).where(Entity.id.in_(used))) if e.kind == "trust_score"]
    assert {e.attributes["source"] for e in weighed} == {"Open Library", "Embedded file metadata"}


# --- series and position as chosen facts (#188) --------------------------------------------------------------------


def _with_series_claims(session, file_series=None, audnexus_series=None, title="x"):
    media = _library_made(session, title=title, isbn="9780441172719")
    session.add(Identifier(media_id=media.id, scheme="asin", value="B000SEIBB8", created_at=NOW))
    session.flush()
    if file_series:
        _item(session, media, title=title, series=file_series[0], series_index=file_series[1])
    if audnexus_series:
        say(session, "Audnexus", "asin:B000SEIBB8", title=title, series=audnexus_series[0],
            series_position=audnexus_series[1], series_asin="B0SERIES01")
    return media


def test_sources_that_agree_on_a_series_link_a_media_that_has_none_and_say_so_once(session):
    media = _with_series_claims(session, ("Dune", 1.0), ("dune", 1.0))

    first = choose_in(session, media)
    second = choose_in(session, media)

    assert first["series"].status == chooser.APPLIED and second["series"].status == chooser.UNCHANGED
    [entry] = media.series_memberships
    assert (entry.series.name.casefold(), entry.position, entry.is_primary) == ("dune", 1.0, True)
    attributes = chosen(session, media, "series")
    assert sorted(attributes["sources"]) == ["Audnexus", "Embedded file metadata"]
    assert attributes["value"]["name"].casefold() == "dune" and attributes["disputed"] is False


def test_two_sources_that_disagree_on_the_series_give_a_chosen_series_with_the_runner_up(session):
    media = _with_series_claims(session, ("Dune Chronicles", 1.0), ("Arrakis Cycle", 1.0))

    done = choose_in(session, media)

    assert done["series"].status == chooser.APPLIED and done["series"].disputed is True
    attributes = chosen(session, media, "series")
    assert attributes["runner_up"]["value"]["name"] != attributes["value"]["name"]
    assert len(media.series_memberships) == 1  # one is linked; the library never links both or merges


def test_a_series_a_member_chose_is_never_replaced_and_the_other_claim_waits(session):
    from libraryassembler.library import series as series_service

    media = _with_series_claims(session, ("Dune", 1.0), ("Dune", 1.0))
    series_service.link(session, SAM, media.id, "My Own Shelf", position=3)

    done = choose_in(session, media)

    assert done["series"].status == chooser.WAITING
    assert [entry.series.name for entry in media.series_memberships] == ["My Own Shelf"]
    assert history.waiting_value(session, media.id, "series").attributes["value"]["name"] in ("Dune", "dune")


def test_series_facts_compare_by_name_and_place():
    from libraryassembler.truth import facts

    one = facts.fact_key("series", {"name": "The Dune Chronicles", "position": 1})
    assert one == facts.fact_key("series", {"name": "dune chronicles", "position": 1.0})
    assert one != facts.fact_key("series", {"name": "dune chronicles", "position": 2})
    assert facts.fact_key("series", {"name": "", "position": 1}) is None
    assert facts.implication("series")(one, facts.fact_key("series", {"name": "Dune Chronicles", "position": 2})) > 0
    assert facts.implication("series")(one, facts.fact_key("series", {"name": "Other", "position": 1})) < 0


# --- the facts a member sets by hand (#266) --------------------------------------------------------------------------


def test_a_narrator_publisher_year_and_language_a_member_set_survive_a_refresh_and_can_be_taken_back(session):
    media = book(session)
    say(session, "Open Library", f"isbn:{ISBN}", publisher="Tor", year=2010, narrators=["Michael Kramer"])
    choose_in(session, media)

    fields.edit(session, SAM, media.id, {"publisher": "Tor Books", "year": "2011", "narrators": "Kate Reading",
                                         "language": " English "})
    again = choose_in(session, media)

    assert [again[name].status for name in ("publisher", "year", "narrators")] == [chooser.KEPT] * 3
    assert fields.value_of(session, media, "publisher") == "Tor Books"
    assert fields.value_of(session, media, "year") == 2011
    assert fields.value_of(session, media, "narrators") == ["Kate Reading"]
    assert fields.value_of(session, media, "language") == "English"
    assert fields.member_set(session, media, "publisher")

    fields.revert(session, SAM, media.id, "publisher")  # back to what the library had chosen
    assert fields.value_of(session, media, "publisher") == "Tor"
    fields.revert(session, SAM, media.id, "language")  # nothing before it: cleared
    assert fields.value_of(session, media, "language") is None


def test_the_hand_edited_facts_are_checked(session):
    media = book(session)

    for field, value in (("year", "nineteen eighty-four"), ("year", 3000), ("publisher", "x" * 201),
                         ("narrators", 5)):
        with pytest.raises(Exception) as refused:
            fields.edit(session, SAM, media.id, {field: value})
        assert getattr(refused.value, "code", "") == "media_field_invalid"
    assert history.latest_value(session, media.id, "year") is None
