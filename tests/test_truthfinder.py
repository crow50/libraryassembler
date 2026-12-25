"""TruthFinder and the per-field facts (ADR 0008, #177).

The module is tested on the paper's own worked example, Table 1 of Yin, Han and Yu (KDD 2007): the authors of "Rapid
Contextual Design" as seven bookstores list them. **The paper prints no numbers for that example**, so there is
nothing published to compare against; what it does say, in words, is tested: that the full author set is the true one,
that A1 Books gives the most accurate information, and that a partial list (Powell's) supports the full one. Each
equation is checked against a value worked out by hand in a comment beside it.
"""
from __future__ import annotations

import math

import pytest
from libraryassembler.truth import facts, truthfinder
from libraryassembler.truth.truthfinder import Claim, confidences, discover, trust_score

TAU_09 = -math.log(0.1)  # equation 3 for t = 0.9: 2.302585...


def no_implication(first, second) -> float:
    return 0.0


# --- the equations, by hand --------------------------------------------------------------------------------------


def test_equation_3_trust_score_adds_across_sources():
    assert trust_score(0.9) == pytest.approx(2.302585, abs=1e-6)
    assert trust_score(0.99) == pytest.approx(2 * trust_score(0.9), abs=1e-9)  # the paper's own example under eq. 3
    assert trust_score(0.0) == 0.0


def test_equations_5_7_and_8_one_object_two_sources_agree():
    # sigma(f) = 2 * 2.302585 = 4.60517 (lemma 1); s(f) = 1 / (1 + e^(-0.3 * 4.60517)) = 0.79924 (equation 8)
    result = confidences({"A": ["w1", "w2"]}, {"w1": 0.9, "w2": 0.9}, no_implication)
    assert result["A"] == pytest.approx(0.799240, abs=1e-6)


def test_equation_8_one_source_alone():
    # sigma = 2.302585; s = 1 / (1 + e^(-0.3 * 2.302585)) = 0.666139
    assert confidences({"A": ["w1"]}, {"w1": 0.9}, no_implication)["A"] == pytest.approx(0.666139, abs=1e-6)


def test_equation_6_a_conflicting_fact_lowers_confidence():
    # Two sources, one fact each, imp = -0.5 both ways: sigma* = 2.302585 + 0.5 * 2.302585 * (-0.5) = 1.726939,
    # s = 1 / (1 + e^(-0.3 * 1.726939)) = 0.626699
    result = confidences({"A": ["w1"], "B": ["w2"]}, {"w1": 0.9, "w2": 0.9}, lambda first, second: -0.5)
    assert result["A"] == result["B"] == pytest.approx(0.626699, abs=1e-6)


def test_a_more_trusted_source_wins_a_conflict():
    # tau(0.9) = 2.302585, tau(0.5) = 0.693147; the conflict is -0.5 both ways.
    result = confidences({"A": ["w1"], "B": ["w2"]}, {"w1": 0.9, "w2": 0.5}, lambda first, second: -0.5)
    assert result["A"] > result["B"]


def test_a_source_that_says_a_thing_twice_says_it_once():
    once = confidences({"A": ["w1"]}, {"w1": 0.9}, no_implication)
    twice = confidences({"A": ["w1", "w1"]}, {"w1": 0.9}, no_implication)
    assert once == twice


def test_equation_1_trust_is_the_mean_confidence_of_the_facts_a_source_claims():
    # One iteration, no implication: w1 claims A (with w2) on o1 and C alone on o2.
    claims = [Claim("w1", "o1", "A"), Claim("w2", "o1", "A"), Claim("w1", "o2", "C")]
    result = discover(claims, no_implication, {"w1": 0.9, "w2": 0.9}, max_iterations=1)
    s_agreed, s_alone = 0.799240, 0.666139
    assert result.confidence[("o1", "A")] == pytest.approx(s_agreed, abs=1e-6)
    assert result.confidence[("o2", "C")] == pytest.approx(s_alone, abs=1e-6)
    assert result.trust["w1"] == pytest.approx((s_agreed + s_alone) / 2, abs=1e-6)
    assert result.trust["w2"] == pytest.approx(s_agreed, abs=1e-6)
    assert result.iterations == 1
    assert result.claims == {"w1": 2, "w2": 1}


# --- iterating -------------------------------------------------------------------------------------------------


def test_a_source_that_agrees_with_the_others_is_trusted_more_than_one_that_does_not():
    # Five books. w1 and w2 always agree; w3 disagrees with them on every one.
    claims = []
    for book in range(5):
        claims += [Claim("w1", book, "right"), Claim("w2", book, "right"), Claim("w3", book, f"wrong {book}")]
    result = discover(claims, lambda first, second: -0.5)
    assert result.trust["w1"] == result.trust["w2"] > result.trust["w3"]
    assert all(result.best(book) == "right" for book in range(5))
    assert result.converged and result.iterations <= truthfinder.MAX_ITERATIONS


def test_learned_trust_can_overturn_the_start():
    # w3 starts the most trusted but is wrong on four books out of five where w1 and w2 agree; on the fifth, where
    # only w3 and w1 are left to disagree, what the library has learned decides it.
    claims = []
    for book in range(4):
        claims += [Claim("w1", book, "x"), Claim("w2", book, "x"), Claim("w3", book, "y")]
    claims += [Claim("w1", 4, "x"), Claim("w3", 4, "y")]
    start = {"w1": 0.7, "w2": 0.7, "w3": 0.9}
    assert max(confidences({"x": ["w1"], "y": ["w3"]}, start, lambda a, b: -0.5).items(), key=lambda i: i[1])[0] == "y"
    result = discover(claims, lambda first, second: -0.5, start)
    assert result.trust["w3"] < result.trust["w1"]
    assert result.best(4) == "x"


def test_no_claims_and_the_iteration_cap():
    empty = discover([], no_implication)
    assert empty.trust == {} and empty.confidence == {} and empty.converged and empty.best("o") is None
    claims = [Claim("w1", 1, "A"), Claim("w2", 1, "B")]
    capped = discover(claims, lambda first, second: -0.5, {"w1": 0.9, "w2": 0.3}, max_iterations=2, delta=0.0)
    assert capped.iterations == 2


def test_a_source_the_caller_does_not_know_starts_at_the_initial_trust():
    result = discover([Claim("new", 1, "A")], no_implication, max_iterations=1)
    assert result.confidence[(1, "A")] == pytest.approx(0.666139, abs=1e-6)


# --- the paper's Table 1 ---------------------------------------------------------------------------------------

TABLE_1 = {
    "A1 Books": ["Karen Holtzblatt", "Jessamyn Burns Wendell", "Shelley Wood"],
    "Powell's books": ["Holtzblatt, Karen"],
    "Cornwall books": ["Holtzblatt-Karen", "Wendell-Jessamyn Burns", "Wood"],
    "Mellon's books": ["Wendell, Jessamyn"],
    "Lakeside books": ["WENDELL, JESSAMYNHOLTZBLATT", "KARENWOOD", "SHELLEY"],
    "Blackwell online": ["Wendell", "Jessamyn", "Holtzblatt", "Karen", "Wood", "Shelley"],
    "Barnes & Noble": ["Karen Holtzblatt", "Jessamyn Wendell", "Shelley Wood"],
}
TRUE_AUTHORS = facts.fact_key("authors", TABLE_1["A1 Books"])


def table_1(without: tuple[str, ...] = ()):
    return [Claim(site, "Rapid Contextual Design", facts.fact_key("authors", names))
            for site, names in TABLE_1.items() if site not in without]


def test_table_1_the_full_author_set_wins_and_a1_books_is_the_most_trusted():
    result = discover(table_1(), facts.implication("authors"))
    assert result.best("Rapid Contextual Design") == TRUE_AUTHORS
    assert result.trust["A1 Books"] == max(result.trust.values())
    # Barnes & Noble writes the same people the same way round: one fact with A1 Books.
    assert result.trust["Barnes & Noble"] == pytest.approx(result.trust["A1 Books"])
    for incomplete_or_wrong in ("Powell's books", "Lakeside books", "Cornwall books", "Blackwell online"):
        assert result.trust[incomplete_or_wrong] < result.trust["A1 Books"]


def test_table_1_an_incomplete_list_supports_the_full_one():
    # "Powell's books" lists only Holtzblatt: the paper says that is probably a partial fact, so it supports the full
    # set (imp = z/x - 0.5 = +0.5) rather than contradicting it. One pass with every site trusted alike, so only the
    # extra claim differs.
    def full_set_confidence(sites):
        supporters: dict = {}
        for site in sites:
            supporters.setdefault(facts.fact_key("authors", TABLE_1[site]), []).append(site)
        return confidences(supporters, {}, facts.implication("authors"))[TRUE_AUTHORS]

    others = [site for site in TABLE_1 if site != "Powell's books"]
    assert full_set_confidence(others + ["Powell's books"]) > full_set_confidence(others)


# --- the facts ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("spelling", ["Jessamyn Burns Wendell", "Wendell, Jessamyn", "J. Wendell", "jessamyn wendell"])
def test_a_person_is_one_key_however_it_is_written(spelling):
    assert facts.person_key(spelling) == "j wendell"


def test_a_single_word_is_the_word_and_nothing_is_empty():
    assert facts.person_key("Plato") == "plato"
    assert facts.person_key("  ") == ""


def test_the_same_title_is_one_fact_and_a_different_one_is_not():
    assert facts.fact_key("title", "The Hobbit") == facts.fact_key("title", "hobbit!")
    assert facts.fact_key("title", "The Hobbit") != facts.fact_key("title", "The Silmarillion")
    assert facts.fact_key("title", "") is None and facts.fact_key("title", None) is None


def test_authors_are_a_set_so_order_does_not_matter():
    assert facts.fact_key("authors", ["A B", "C D"]) == facts.fact_key("authors", ["D, C", "B, A"])
    assert facts.fact_key("authors", []) is None


def test_durations_within_a_minute_are_one_fact_and_years_must_be_equal():
    assert facts.fact_key("runtime_seconds", 3600) == facts.fact_key("runtime_seconds", 3629)
    assert facts.fact_key("runtime_seconds", 3600) != facts.fact_key("runtime_seconds", 3900)
    assert facts.fact_key("year", 1937) != facts.fact_key("year", 1938)
    assert facts.fact_key("year", 0) is None


def test_implication_is_between_minus_one_and_one_and_conflict_is_negative():
    pairs = (("title", "the hobbit", "a hobbit tale"), ("authors", frozenset({"a b"}), frozenset({"c d"})),
             ("year", 1937, 1990), ("runtime_seconds", 60, 6000))
    for field, one, other in pairs:
        assert -1 <= facts.implication(field)(one, other) <= 1
    assert facts.implication("authors")(frozenset({"a b"}), frozenset({"c d"})) < 0
    assert facts.implication("year")(1937, 1938) == 0 and facts.implication("year")(1937, 1990) < 0
    similar = facts.implication("title")("hobbit", "hobbit there and back again")
    assert similar > facts.implication("title")("hobbit", "zebra")


def test_a_field_truth_discovery_does_not_choose_is_refused():
    with pytest.raises(ValueError):
        facts.fact_key("description", "text")
    with pytest.raises(ValueError):
        facts.implication("identifiers")
