"""Names compared the way the library compares them: case, punctuation and a leading "The" do not matter."""
from __future__ import annotations

import re
import unicodedata

_SUFFIX = re.compile(r"(?:,\s*|\s)(?:jr|sr|ii|iii|iv)\.?$", re.IGNORECASE)


def key_of(text: str) -> str:
    """Text for comparing: Unicode-folded, punctuation and spacing gone, a leading "The" dropped.

    "The Lord of the Rings", "lord of the rings" and "Lord-of-the-Rings!" are the same; "Thereafter" is not "after".
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    words = re.sub(r"[\W_]+", " ", folded).split()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def main_title(title: str) -> str:
    """The title without its subtitle: "Leviathan Wakes: A Novel" is "Leviathan Wakes" (a colon, or a spaced dash, ends
    the main title). A title that has none is itself."""
    head = re.split(r":\s|\s[-–—]\s", title, maxsplit=1)[0].strip()
    return head or title


def _author_key(name: str) -> str:
    """Read "Last, First" in given-name order, keeping a suffix such as "Jr." at the end."""
    text = unicodedata.normalize("NFKC", name).strip()
    suffix = _SUFFIX.search(text)
    core = text[:suffix.start()] if suffix else text
    family, _, given = core.partition(",")
    if family.strip() and given.strip() and "," not in given:
        return key_of(f"{given} {family}{suffix.group() if suffix else ''}")
    return key_of(text)


def author_keys(names: list[str]) -> frozenset[str]:
    """Compare the full names of all authors, regardless of the order in which they are credited."""
    return frozenset(key for key in (_author_key(name) for name in names) if key)


__all__ = ["author_keys", "key_of", "main_title"]
