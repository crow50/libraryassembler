"""TruthFinder: which of several conflicting claims is true, and how far each source can be trusted (ADR 0008).

This is Yin, Han and Yu, "Truth Discovery with Multiple Conflicting Information Providers on the Web", KDD 2007,
written out as a small module of our own (the ``truthdiscovery`` package cannot be installed beside the app, ADR 0008).
The paper's names are kept so the code can be read beside it:

* a **source** is a web site in the paper; here a metadata provider, embedded file metadata or a Calibre record;
* an **object** is the thing a fact is about (here one field of one media) and a **fact** is one value claimed for it;
* ``t(w)`` is a source's trustworthiness, ``s(f)`` a fact's confidence (equations 1 to 8).

It is pure: values in, values out. It knows nothing of the database, of fields or of what a fact looks like; the caller
says how much one fact implies another. Facts only need to be hashable.
"""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

#: The paper's settings (section 4): the weight of related facts and the dampening factor.
RHO = 0.5
GAMMA = 0.3
#: Every source starts from the same trust unless the caller says otherwise (the paper uses 0.9).
INITIAL_TRUST = 0.9
#: Spec section 8: stop at 20 iterations or when the trust vector changes by less than this (1 minus cosine similarity).
MAX_ITERATIONS = 20
DELTA = 0.001
#: Trust is kept below 1 so that ``-ln(1 - t)`` stays finite.
_CEILING = 1 - 1e-9

#: ``imp(f1 -> f2)``: how much f1's confidence should raise (above 0) or lower (below 0) f2's, between -1 and 1.
Implication = Callable[[Hashable, Hashable], float]


@dataclass(frozen=True, slots=True)
class Claim:
    """A source says that ``fact`` is true of ``object``."""

    source: str
    object: Hashable
    fact: Hashable


@dataclass(slots=True)
class Result:
    """What a run found: each source's trust, each fact's confidence, and how the iteration ended."""

    trust: dict[str, float]
    #: ``(object, fact)`` to its confidence ``s(f)``.
    confidence: dict[tuple[Hashable, Hashable], float]
    iterations: int
    converged: bool
    #: How many distinct facts each source claimed: what its trust rests on.
    claims: dict[str, int] = field(default_factory=dict)

    def best(self, object: Hashable) -> Hashable | None:
        """The most confident fact about an object, or ``None`` if nothing was claimed about it."""
        facts = [(confidence, fact) for (about, fact), confidence in self.confidence.items() if about == object]
        return max(facts, key=lambda item: item[0])[1] if facts else None


def trust_score(trust: float) -> float:
    """Equation 3: ``tau(w) = -ln(1 - t(w))``, so that two sources' scores add (lemma 1)."""
    return -math.log(1 - min(max(trust, 0.0), _CEILING))


def confidences(
    supporters: Mapping[Hashable, Iterable[str]],
    trust: Mapping[str, float],
    implication: Implication,
    *,
    rho: float = RHO,
    gamma: float = GAMMA,
    initial: float = INITIAL_TRUST,
) -> dict[Hashable, float]:
    """The confidence of each fact about ONE object, given who claims each and how far each source is trusted.

    ``supporters`` maps a fact to the sources that claim it. This is equations 5 to 8: the fact's score is the sum of
    its sources' trust scores, adjusted by the facts that imply it or contradict it, then squashed by the logistic
    function. A single lookup uses it with the current trust and no iteration.
    """
    score = {fact: sum(trust_score(trust.get(source, initial)) for source in set(sources))
             for fact, sources in supporters.items()}
    result: dict[Hashable, float] = {}
    for fact in score:
        adjusted = score[fact] + rho * sum(score[other] * implication(other, fact) for other in score if other != fact)
        result[fact] = _logistic(gamma * adjusted)
    return result


def _logistic(x: float) -> float:
    # Equation 8, written so that a large negative x cannot overflow.
    if x >= 0:
        return 1 / (1 + math.exp(-x))
    grown = math.exp(x)
    return grown / (1 + grown)


def discover(
    claims: Sequence[Claim],
    implication: Implication,
    trust: Mapping[str, float] | None = None,
    *,
    rho: float = RHO,
    gamma: float = GAMMA,
    initial: float = INITIAL_TRUST,
    max_iterations: int = MAX_ITERATIONS,
    delta: float = DELTA,
) -> Result:
    """Learn each source's trust and each fact's confidence from the claims, iterating to a stable state.

    Starts from ``trust`` (a source it does not list starts at ``initial``). Each round computes every fact's
    confidence from the sources' trust (equations 3 to 8) and then every source's trust as the mean confidence of the
    facts it claims (equation 1). It stops when the trust vector's cosine similarity with the last round's is within
    ``delta`` of 1, or after ``max_iterations``. A source claims a fact once, however many times it says it.
    """
    start = dict(trust or {})
    by_object: dict[Hashable, dict[Hashable, set[str]]] = defaultdict(lambda: defaultdict(set))
    for claim in claims:
        by_object[claim.object][claim.fact].add(claim.source)
    facts_of: dict[str, list[tuple[Hashable, Hashable]]] = defaultdict(list)
    for about, facts in by_object.items():
        for fact, sources in facts.items():
            for source in sources:
                facts_of[source].append((about, fact))
    current = {source: min(start.get(source, initial), _CEILING) for source in facts_of}
    confidence: dict[tuple[Hashable, Hashable], float] = {}
    iterations, converged = 0, not facts_of
    while not converged and iterations < max_iterations:
        iterations += 1
        for about, facts in by_object.items():
            for fact, value in confidences(facts, current, implication, rho=rho, gamma=gamma, initial=initial).items():
                confidence[(about, fact)] = value
        updated = {source: sum(confidence[key] for key in keys) / len(keys) for source, keys in facts_of.items()}
        converged = _cosine(current, updated) >= 1 - delta
        current = updated
    return Result(current, confidence, iterations, converged, {source: len(keys) for source, keys in facts_of.items()})


def _cosine(old: Mapping[str, float], new: Mapping[str, float]) -> float:
    names = list(new)
    dot = sum(old[name] * new[name] for name in names)
    norm = math.sqrt(sum(old[name] ** 2 for name in names)) * math.sqrt(sum(new[name] ** 2 for name in names))
    return dot / norm if norm else 1.0


__all__ = ["Claim", "DELTA", "GAMMA", "INITIAL_TRUST", "Implication", "MAX_ITERATIONS", "RHO", "Result",
           "confidences", "discover", "trust_score"]
