"""Names compared the way the library compares them: case, punctuation and a leading "The" do not matter."""
from __future__ import annotations

import re
import unicodedata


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


def author_keys(names: list[str]) -> frozenset[str]:
    """The authors of a media as a set of comparing keys, so order and spelling of case do not matter."""
    return frozenset(key for key in (key_of(name) for name in names) if key)


__all__ = ["author_keys", "key_of", "main_title"]
