"""Names compared the way the library compares them: case, punctuation and a leading "The" do not matter."""
from __future__ import annotations

import re
import unicodedata

_AUTHOR_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v", "phd", "md", "esq"})
_EDITION_TAG = re.compile(
    r"\s*[\(\[]\s*(?:unabridged|abridged|retail|complete|dramatized|dramatised|"
    r"full\s+cast|graphic\s+audio|audiobook|ebook|e-book|digital|epub|mobi|m4b|mp3|"
    r"v\d+(?:\.\d+)*)\s*[\)\]]\s*$",
    re.IGNORECASE,
)
_SERIES_PREFIX = re.compile(
    r"^[A-Za-z].*?\s+(?:(?:book|vol(?:ume)?|part|no\.?|#)\s*)?\d+(?:\.\d+)?\s+[-–—]\s+(.+)$",
    re.IGNORECASE,
)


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


def strip_edition_tags(title: str) -> str:
    """Drop trailing edition/format tags like '(Unabridged)' or '(v5.0)' from a title (#295)."""
    current = title.strip()
    while current:
        trimmed = _EDITION_TAG.sub("", current).strip()
        if trimmed == current or not trimmed:
            break
        current = trimmed
    return current or title


def strip_series_prefix(title: str) -> str:
    """Drop a leading '<Series> <N> - ' prefix from a title, returning the title after the dash if present (#295)."""
    match = _SERIES_PREFIX.match(title.strip())
    return match.group(1).strip() if match else title


def title_parts(title: str) -> tuple[str, str]:
    """Return ``(base_key, subtitle_key)`` after stripping edition tags and leading series prefixes (#288, #295)."""
    cleaned = strip_series_prefix(strip_edition_tags(title))
    head = main_title(cleaned)
    full_key = key_of(cleaned)
    head_key = key_of(head)
    if head_key and head_key != full_key:
        tail = cleaned[len(head):].lstrip(" :-–—")
        return head_key, key_of(tail)
    return full_key, ""


def normalise_author(name: str) -> str:
    """Put 'Last, First' (and 'Last, First, Jr.') into 'First Last' order while leaving 'First Last, Jr.' alone."""
    parts = [part.strip() for part in name.split(",")]
    if len(parts) == 2 and parts[0] and parts[1]:
        if key_of(parts[1]) not in _AUTHOR_SUFFIXES:
            return f"{parts[1]} {parts[0]}"
    elif len(parts) == 3 and parts[0] and parts[1] and parts[2]:
        if key_of(parts[2]) in _AUTHOR_SUFFIXES:
            return f"{parts[1]} {parts[0]} {parts[2]}"
    return name


def author_keys(names: list[str]) -> frozenset[str]:
    """The authors of a media as a set of comparing keys, so order, 'Last, First' and case do not matter (#288)."""
    return frozenset(key for key in (key_of(normalise_author(name)) for name in names) if key)


__all__ = ["author_keys", "key_of", "main_title", "normalise_author", "strip_edition_tags",
           "strip_series_prefix", "title_parts"]
