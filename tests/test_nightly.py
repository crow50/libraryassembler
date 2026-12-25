"""The nightly truth discovery job (#180, ADR 0008): trust learned across the library, then every media chosen again."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler import cli as cli_module
from libraryassembler import workers
from libraryassembler.database import session_scope
from libraryassembler.ingestion import dropfolder, identify
from libraryassembler.ingestion.models import Arrival, Item
from libraryassembler.library import fields
from libraryassembler.library import media as media_service
from libraryassembler.members import Acting, Role
from libraryassembler.metadata import cache
from libraryassembler.metadata.providers import Record
from libraryassembler.provenance import history
from libraryassembler.provenance.models import Activity, Derivation, Entity, Usage
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, Through
from libraryassembler.truth import chooser, nightly, sources, trust
from sqlalchemy import select

SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)
NOON = datetime(2026, 12, 25, 12, 0).astimezone()  # server time, whatever the server's zone is


@pytest.fixture
def session(app):
    with app.app_context(), session_scope(app) as session:
        yield session


def isbn(number: int) -> str:
    body = f"978000{number:06d}"
    total = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(body))
    return body + str((10 - total % 10) % 10)


def made(session, number, title="placeholder"):
    """A media the library made (no member typed its title) with an ISBN and an ASIN."""
    media = media_service.create_media(
        session, identify.library_acting(Through.BACKGROUND), kind="book", title=title,
        identifier_pairs=[("isbn", isbn(number)), ("asin", f"B0{number:08d}")])
    return media


def put(session, provider, media, **record):
    scheme, value = ("isbn", next(i.value for i in media.identifiers if i.scheme == "isbn")) \
        if provider == "Open Library" else ("asin", next(i.value for i in media.identifiers if i.scheme == "asin"))
    cache.put(session, provider, f"{scheme}:{value}", [Record(provider=provider, **{"title": "t", **record})])


def file_says(session, media, **evidence):
    arrival = Arrival(kind="book", source="upload", origin="/tmp/x", created_at=NOON)
    session.add(arrival)
    session.flush()
    session.add(Item(arrival_id=arrival.id, kind="book", state="organized", label="x", format="epub",
                     evidence={"source": "epub", **evidence}, media_id=media.id, created_at=NOON, updated_at=NOON))
    session.flush()


def library_with_a_bad_provider(session, books=30):
    """Open Library agrees with the files; Audnexus is wrong about every title."""
    for number in range(1, books + 1):
        media = made(session, number)
        file_says(session, media, title=f"Real Title {number}")
        put(session, "Open Library", media, title=f"Real Title {number}")
        put(session, "Audnexus", media, title=f"Nonsense {number}")


# --- learning -----------------------------------------------------------------------------------------------------


def test_a_provider_that_disagrees_with_the_others_is_trusted_less_and_the_run_is_in_history(session):
    library_with_a_bad_provider(session)

    done = nightly.run(session, now=NOON)

    scores = trust.current(session)
    audnexus, open_library = scores[("Audnexus", "title")], scores[("Open Library", "title")]
    # Seeded the other way round (Audnexus 0.8, Open Library 0.7), 30 books of evidence turn the order over.
    assert audnexus.value < sources.seed("Audnexus") - 0.05 and open_library.value > sources.seed("Open Library") + 0.05
    assert open_library.value > audnexus.value
    assert audnexus.claims == open_library.claims == 30 and audnexus.computed_at == NOON.astimezone(timezone.utc)
    assert done.media == 30 and done.scores >= 3
    run = session.scalar(select(Activity).where(Activity.kind == ActivityKind.TRUTH_DISCOVERY_RUN.value))
    assert run.outcome == "succeeded" and run.through == "background"
    assert [a.agent.name for a in run.associations] == ["scheduler"]


def test_a_second_run_used_the_first_runs_scores_and_derived_its_own_from_them(session):
    library_with_a_bad_provider(session)
    nightly.run(session, now=NOON)
    first = trust.entities(session)[("Audnexus", "title")]

    nightly.run(session, now=NOON + timedelta(days=1))

    second = trust.entities(session)[("Audnexus", "title")]
    assert second.id != first.id
    derived = select(Derivation.used_entity_id).where(Derivation.generated_entity_id == second.id)
    assert session.scalar(derived) == first.id
    assert first.id in session.scalars(select(Usage.entity_id).where(Usage.activity_id == second.generated_by_id)).all()
    assert len(session.scalars(select(Activity).where(Activity.kind == "truth_discovery_run")).all()) == 2
    # the first score is still there, to show the trust changing
    assert session.get(Entity, first.id).attributes["trust"] == pytest.approx(first.attributes["trust"])


def test_a_library_with_few_books_learns_little_and_the_seeds_carry_it(session):
    for number in (1, 2):
        media = made(session, number)
        file_says(session, media, title=f"Real Title {number}")
        put(session, "Audnexus", media, title=f"Nonsense {number}")

    nightly.run(session, now=NOON)

    for source in ("Audnexus", "Embedded file metadata"):
        assert abs(trust.current(session)[(source, "title")].value - sources.seed(source)) < 0.1


def test_a_winner_can_flip_when_trust_moves(session):
    library_with_a_bad_provider(session)
    contested = made(session, 99, title="Seeded Winner")
    put(session, "Audnexus", contested, title="Audnexus Title")
    put(session, "Open Library", contested, title="Open Library Title")
    before = NOON - timedelta(hours=1)  # the run's time is NOON, so the first choice must be earlier than it
    assert chooser.choose_media(session, contested.id, now=before)[0].status == chooser.APPLIED
    assert contested.title == "Audnexus Title"  # the seeds say Audnexus (0.8) over Open Library (0.7)

    done = nightly.run(session, now=NOON)

    assert contested.title == "Open Library Title" and done.changed >= 1
    origin = history.field_origin(session, contested.id, "title")
    assert origin.current.source.name == "Open Library"
    assert [step.value for step in origin.derived_from][0] == "Audnexus Title"


def test_a_members_edit_survives_the_run(session):
    library_with_a_bad_provider(session)
    mine = made(session, 50, title="x")
    put(session, "Audnexus", mine, title="Audnexus Title")
    fields.edit(session, SAM, mine.id, {"title": "My Own Title"})

    nightly.run(session, now=NOON)

    assert mine.title == "My Own Title"
    assert history.field_origin(session, mine.id, "title").current.origin == "person"


def test_a_run_over_an_empty_library_is_recorded_and_changes_nothing(session):
    done = nightly.run(session, now=NOON)

    assert (done.scores, done.media, done.changed) == (0, 0, 0)
    assert len(session.scalars(select(Activity).where(Activity.kind == "truth_discovery_run")).all()) == 1


# --- when it is due -----------------------------------------------------------------------------------------------


def test_the_run_is_due_once_a_day_after_three_in_the_morning(session):
    assert nightly.due(session, NOON)  # never run
    nightly.run(session, now=NOON)
    assert not nightly.due(session, NOON + timedelta(hours=5))
    assert not nightly.due(session, NOON + timedelta(hours=14))  # 02:00 the next day: before the hour
    assert nightly.due(session, NOON + timedelta(hours=16))  # 04:00 the next day
    # a run that was made at 01:00 does not count for the day that began at 03:00 the day before
    early = NOON.replace(hour=1)
    other = early + timedelta(days=3)
    assert nightly.due(session, other + timedelta(hours=1))


# --- the worker --------------------------------------------------------------------------------------------------


def test_a_tick_runs_it_once_in_a_day_and_not_twice(app):
    watcher = dropfolder.Watcher()
    first = workers.tick(app, watcher, 0, wall=NOON)
    second = workers.tick(app, watcher, 31, wall=NOON + timedelta(seconds=30))
    next_day = workers.tick(app, watcher, 62, wall=NOON + timedelta(hours=16))

    assert (first["truth"], second["truth"], next_day["truth"]) == (1, 0, 1)


def test_a_failed_run_is_logged_and_tried_again_in_an_hour_not_at_every_tick(app, monkeypatch, caplog):
    calls = []

    def broken(session, *args, **kwargs):
        calls.append(1)
        raise RuntimeError("the database went away")

    monkeypatch.setattr(nightly, "run", broken)
    watcher = dropfolder.Watcher()

    results = [workers.tick(app, watcher, 0, wall=NOON)["truth"],
               workers.tick(app, watcher, 31, wall=NOON + timedelta(seconds=30))["truth"],
               workers.tick(app, watcher, 62, wall=NOON + timedelta(hours=1, minutes=1))["truth"]]

    assert results == [0, 0, 0] and len(calls) == 2
    assert "nightly truth discovery run failed" in caplog.text


# --- the API and the command ----------------------------------------------------------------------------------------


@pytest.fixture
def keys(ready_app, add_member, sign_in):
    app = ready_app
    add_member(app, "Ana", role="admin")
    add_member(app, "Sam", role="member")
    out = {}
    for name in ("Ana", "Sam"):
        client = app.test_client()
        assert sign_in(client, name).status_code == 303
        for scope in ("read_only", "read_write"):
            token = re.search(r'name="csrf_token" value="([^"]+)"',
                              client.get("/account").get_data(as_text=True)).group(1)
            client.post("/account/keys", data={"csrf_token": token, "label": f"{name}-{scope}", "scope": scope,
                                               "expiry": "never"})
            page = client.get("/account").get_data(as_text=True)
            out[(name, scope)] = re.findall(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}", page)[-1]
    return app, out


def test_the_run_endpoint_needs_an_admins_read_write_key_and_says_what_it_covered(keys):
    app, key = keys
    with app.app_context(), session_scope(app) as session:
        library_with_a_bad_provider(session, books=4)

    def post(who, scope):
        return app.test_client().post("/api/v1/truth-discovery/run",
                                      headers={"Authorization": f"Bearer {key[(who, scope)]}"})

    done = post("Ana", "read_write")
    assert done.status_code == 200
    body = done.get_json()
    assert body["media"] == 4 and body["scores"] >= 3
    assert set(body) == {"scores", "media", "changed", "waiting", "disputed"}
    assert post("Ana", "read_only").status_code == 403
    refused = post("Sam", "read_write")
    assert refused.status_code == 403 and refused.get_json()["reason"] == "role_admin_only"
    assert app.test_client().post("/api/v1/truth-discovery/run").status_code == 401
    assert "/api/v1/truth-discovery/run" in app.test_client().get("/api/v1/openapi.json").get_json()["paths"]
    with app.app_context(), session_scope(app) as session:
        run = session.scalars(select(Activity).where(Activity.kind == "truth_discovery_run")
                              .order_by(Activity.id.desc())).first()
        assert run.through == "api" and {a.agent.name for a in run.associations} >= {"Ana"}


def test_the_command_runs_it_and_says_what_it_covered(app, monkeypatch):
    from click.testing import CliRunner

    with app.app_context(), session_scope(app) as session:
        library_with_a_bad_provider(session, books=3)
    monkeypatch.setattr(cli_module, "create_app", lambda config: app)
    monkeypatch.setattr(cli_module, "_config", lambda: None)

    result = CliRunner().invoke(cli_module.cli, ["truth-discovery", "run"])

    assert result.exit_code == 0, result.output
    assert "looked at 3 media" in result.output
