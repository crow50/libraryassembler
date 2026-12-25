"""Trust scores on the spine and the endpoint that lists them (#178, ADR 0003's amendment, spec section 8)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
from libraryassembler.database import session_scope
from libraryassembler.provenance.models import Activity, Agent, Attribution, Derivation, Entity, Usage
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import ActivityKind, AgentKind, EntityKind, Through
from libraryassembler.truth import sources, trust
from libraryassembler.truth.trust import Score
from sqlalchemy import select

NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)
LIBRARY = Actor.library("scheduler")


@pytest.fixture
def session(app):
    with app.app_context(), session_scope(app) as session:
        yield session


def test_a_source_with_no_score_has_its_seed(session):
    assert trust.get(trust.current(session), "Open Library", "title").value == 0.7
    assert trust.get(trust.current(session), "Hardcover", "authors").value == 0.9
    assert trust.get(trust.current(session), "Audnexus", "narrators").value == 0.8
    assert trust.get(trust.current(session), "Embedded file metadata", "year").value == 0.8
    assert trust.get(trust.current(session), "Calibre record", "title").value == 0.8
    assert trust.get(trust.current(session), "Some provider added later", "title").value == 0.7
    assert not trust.get(trust.current(session), "Open Library", "title").learned


def test_the_seeds_follow_the_spec_order_and_cover_every_named_source():
    assert sources.SEEDS["Hardcover"] > sources.SEEDS["Audnexus"] > sources.SEEDS["Open Library"]
    assert set(sources.SEEDS) == {"Hardcover", "Audnexus", "Open Library", "Embedded file metadata", "Calibre record"}


def test_a_run_records_scores_as_entities_attributed_to_their_source(session):
    run = trust.record_run(session, LIBRARY, through=Through.BACKGROUND, now=NOW,
                           scores={("Open Library", "title"): Score(0.61, 12, learned=0.55),
                                   ("Audnexus", "title"): Score(0.83, 9)})
    entity = run.scores[("Open Library", "title")]
    assert entity.kind == EntityKind.TRUST_SCORE.value and entity.subject_id == "Open Library|title"
    assert entity.attributes == {"source": "Open Library", "field": "title", "trust": 0.61, "seed": 0.7,
                                 "claims": 12, "learned": 0.55}
    assert entity.generated_by is run.activity and run.activity.kind == ActivityKind.TRUTH_DISCOVERY_RUN.value
    agent = session.scalar(select(Agent).join(Attribution, Attribution.agent_id == Agent.id)
                           .where(Attribution.entity_id == entity.id))
    assert (agent.kind, agent.name) == (AgentKind.SERVICE.value, "Open Library")
    now = trust.get(trust.current(session), "Open Library", "title")
    assert (now.value, now.claims, now.learned, now.computed_at) == (0.61, 12, True, NOW)
    # a pair the run did not score is still its seed
    assert trust.get(trust.current(session), "Open Library", "authors").value == 0.7


def test_a_second_run_is_derived_from_the_first_and_both_stay(session):
    first = trust.record_run(session, LIBRARY, through=Through.BACKGROUND, now=NOW,
                             scores={("Open Library", "title"): Score(0.61, 12)})
    second = trust.record_run(session, LIBRARY, through=Through.BACKGROUND, now=NOW + timedelta(days=1),
                              scores={("Open Library", "title"): Score(0.58, 14),
                                      ("Audnexus", "title"): Score(0.83, 3)})
    old, new = first.scores[("Open Library", "title")], second.scores[("Open Library", "title")]
    assert session.scalar(select(Derivation.used_entity_id).where(Derivation.generated_entity_id == new.id)) == old.id
    assert session.scalar(select(Usage.entity_id).where(Usage.activity_id == second.activity.id)) == old.id
    # the first score of a pair has nothing to derive from, and the run used nothing
    assert session.scalar(select(Derivation).where(Derivation.generated_entity_id ==
                                                   second.scores[("Audnexus", "title")].id)) is None
    assert session.scalars(select(Usage).where(Usage.activity_id == first.activity.id)).all() == []
    assert trust.get(trust.current(session), "Open Library", "title").value == 0.58
    assert session.scalar(select(Entity.invalidated_by_id).where(Entity.id == old.id)) is None
    assert len(session.scalars(select(Entity).where(Entity.kind == "trust_score")).all()) == 3
    assert len(session.scalars(select(Activity).where(Activity.kind == "truth_discovery_run")).all()) == 2


def test_the_listing_has_every_source_and_field_and_marks_what_was_learned(session):
    trust.record_run(session, LIBRARY, through=Through.BACKGROUND, now=NOW,
                     scores={("Audnexus", "narrators"): Score(0.9, 40)})
    rows = {(row.source, row.field): row for row in trust.listing(session)}
    assert len(rows) == len(sources.SEEDS) * len(sources.FIELDS)
    assert rows[("Audnexus", "narrators")].value == 0.9 and rows[("Audnexus", "narrators")].claims == 40
    assert rows[("Audnexus", "title")].value == 0.8 and rows[("Audnexus", "title")].claims == 0


def test_a_secret_shaped_attribute_is_still_refused(session):
    with pytest.raises(ValueError):
        trust.record_run(session, LIBRARY, through=Through.BACKGROUND,
                         scores={("la_abcdefgh_" + "x" * 43, "title"): Score(0.5, 1)})


# --- the endpoint -----------------------------------------------------------------------------------------------


@pytest.fixture
def keys(ready_app, add_member, sign_in):
    app = ready_app
    ids = {"Ana": add_member(app, "Ana", role="admin"), "Sam": add_member(app, "Sam", role="member")}
    out = {}
    for name in ids:
        client = app.test_client()
        assert sign_in(client, name).status_code == 303
        token = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/account").get_data(as_text=True)).group(1)
        client.post("/account/keys", data={"csrf_token": token, "label": f"{name}-key", "scope": "read_only",
                                           "expiry": "never"})
        page = client.get("/account").get_data(as_text=True)
        out[name] = re.findall(r"la_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{43}", page)[-1]
    return app, out


def test_the_trust_endpoint_lists_seeds_and_learned_scores_for_an_admin_only(keys):
    app, key = keys
    with app.app_context(), session_scope(app) as session:
        trust.record_run(session, LIBRARY, through=Through.BACKGROUND, now=NOW,
                         scores={("Open Library", "title"): Score(0.61, 12)})

    def call(who):
        return app.test_client().get("/api/v1/truth-discovery/trust", headers={"Authorization": f"Bearer {key[who]}"})

    answer = call("Ana").get_json()["items"]
    by = {(row["source"], row["field"]): row for row in answer}
    assert len(answer) == 30
    assert by[("Open Library", "title")] == {"source": "Open Library", "field": "title", "trust": 0.61, "seed": 0.7,
                                             "claims": 12, "computed_at": NOW.isoformat()}
    assert by[("Hardcover", "title")]["trust"] == 0.9 and by[("Hardcover", "title")]["computed_at"] is None
    refused = call("Sam")
    assert refused.status_code == 403 and refused.get_json()["reason"] == "role_admin_only"
    assert app.test_client().get("/api/v1/truth-discovery/trust").status_code == 401
    assert "/api/v1/truth-discovery/trust" in app.test_client().get("/api/v1/openapi.json").get_json()["paths"]
