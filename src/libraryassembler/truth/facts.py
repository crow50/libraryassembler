"""What counts as the same fact, and how much one fact implies another, for each field it chooses (ADR 0008).

TruthFinder wants facts it can compare and an implication between them: a number from -1 to 1 for how much f1 being
true makes f2 more (above 0) or less (below 0) likely. The paper defines it as similarity minus a base of 0.5, and for
sets of authors as the share of f1's names that f2 also has, minus 0.5, so a source that lists only the first author
supports the full list. The comparisons here are the ADR's: titles and names normalized, years equal or not, durations
equal within a minute. They are spec values and need tuning against a real library.

A fact is a hashable key; ``fact_key`` makes one from what a source said, and ``None`` means it said nothing.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Hashable
from difflib import SequenceMatcher
from typing import Any

from ..library.names import key_of
from .truthfinder import Implication

#: The single-valued facts truth discovery chooses. Identifiers are a union and a description is the most trusted
#: source's, so neither is here (ADR 0008). A series fact is a series name with a place in it (#188).
FIELDS = ("title", "authors", "narrators", "publisher", "year", "runtime_seconds", "series")
#: The paper's threshold for a positive implication.
BASE_SIMILARITY = 0.5
_FLIPPED = re.compile(r"^([^,]+),\s*([^,]+)$")


def person_key(name: str) -> str:
    """A person as they are compared: first initial and surname, so "Jessamyn Burns Wendell", "Wendell, Jessamyn" and
    "J. Wendell" are one. A single word is the word itself."""
    text = unicodedata.normalize("NFKC", name).strip()
    flipped = _FLIPPED.match(text)
    if flipped:
        text = f"{flipped.group(2)} {flipped.group(1)}"
    words = key_of(text).split()
    if not words:
        return ""
    return words[0] if len(words) == 1 else f"{words[0][0]} {words[-1]}"


def _people(value: Any) -> frozenset[str] | None:
    names = [value] if isinstance(value, str) else list(value or [])
    keys = frozenset(key for key in (person_key(str(name)) for name in names) if key)
    return keys or None


def _text(value: Any) -> str | None:
    return key_of(str(value)) or None if value not in (None, "") else None


def _minutes(value: Any) -> int | None:
    return round(int(value) / 60) if value not in (None, "", 0) else None


def _year(value: Any) -> int | None:
    return int(value) if value not in (None, "", 0) else None


def _series(value: Any) -> tuple[str, float | None] | None:
    """A series and the place in it: ``{"name": ..., "position": ...}`` as a name key and a number."""
    name = key_of(str(value.get("name") or "")) if isinstance(value, dict) else ""
    if not name:
        return None
    position = value.get("position")
    return name, float(position) if position not in (None, "") else None


_KEYS: dict[str, Callable[[Any], Hashable | None]] = {
    "title": _text, "publisher": _text, "authors": _people, "narrators": _people, "year": _year,
    "runtime_seconds": _minutes, "series": _series,
}


def fact_key(field: str, value: Any) -> Hashable | None:
    """The fact a source's value is, or ``None`` if it made no claim. The same fact has the same key whoever says it."""
    if field not in _KEYS:
        raise ValueError(f"truth discovery does not choose {field!r}; the fields are {', '.join(FIELDS)}")
    return _KEYS[field](value)


def _by_text(first: Hashable, second: Hashable) -> float:
    return SequenceMatcher(None, str(first), str(second)).ratio() - BASE_SIMILARITY


def _by_set(first: Hashable, second: Hashable) -> float:
    """The paper's: ``z / x - base`` for f1 with x names, f2 sharing z of them. A partial list supports the full one."""
    return len(first & second) / len(first) - BASE_SIMILARITY  # type: ignore[operator]


def _by_distance(first: Hashable, second: Hashable) -> float:
    """Next to each other (a year or a minute apart) is neither support nor contradiction; further is a conflict."""
    return 0.0 if abs(first - second) <= 1 else -BASE_SIMILARITY  # type: ignore[operator]


def _by_series(first: Hashable, second: Hashable) -> float:
    """The same series with another place in it is partly the same claim; another series is a conflict."""
    return 0.25 if first[0] == second[0] else -BASE_SIMILARITY  # type: ignore[index]


_IMPLICATIONS: dict[str, Implication] = {
    "title": _by_text, "publisher": _by_text, "authors": _by_set, "narrators": _by_set, "year": _by_distance,
    "runtime_seconds": _by_distance, "series": _by_series,
}


def implication(field: str) -> Implication:
    """``imp(f1 -> f2)`` for a field's facts, between -1 and 1."""
    if field not in _IMPLICATIONS:
        raise ValueError(f"truth discovery does not choose {field!r}; the fields are {', '.join(FIELDS)}")
    return _IMPLICATIONS[field]


__all__ = ["BASE_SIMILARITY", "FIELDS", "fact_key", "implication", "person_key"]
