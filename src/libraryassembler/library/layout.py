"""Where a copy goes: path components from a naming template (spec 4.9, #146). Pure: no disk, no database.

* Each component is NFC text with the characters filesystems refuse replaced by one fixed character, trailing dots and
  spaces stripped (Windows and SMB refuse them) and capped at 200 bytes without cutting a character in half.
* The author folder is the first credited author as "First Last"; with none it is "Unknown Author". Co-authors are
  in the sidecar, not the path.
* A token with no value leaves its folder out, and tidies what it leaves ("Title ()" becomes "Title").
* A sibling copy of a media is told apart by narrator, then year, then format; a name that is still taken is not used.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from itertools import combinations

#: Characters that some filesystem refuses in a name, and the control characters.
_ILLEGAL = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
REPLACEMENT = "_"
COMPONENT_BYTES = 200
UNKNOWN_AUTHOR = "Unknown Author"
_TOKEN = re.compile(r"\{([^{}]*)\}")
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]")


def cap(text: str, limit: int = COMPONENT_BYTES) -> str:
    """``text`` cut to at most ``limit`` UTF-8 bytes, on a character boundary."""
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", "ignore").rstrip()


def component(text: str, limit: int = COMPONENT_BYTES) -> str:
    """One path component made safe. Never empty: a name that cleans to nothing is the replacement character."""
    cleaned = _ILLEGAL.sub(REPLACEMENT, unicodedata.normalize("NFC", text))
    cleaned = " ".join(cleaned.split()).rstrip(". ").lstrip()
    cleaned = cap(cleaned, limit).rstrip(". ")
    return cleaned if cleaned and cleaned not in (".", "..") else REPLACEMENT


def author_folder(authors: Iterable[str]) -> str:
    """The first credited author as "First Last" ("Sanderson, Brandon" is turned round), else "Unknown Author"."""
    first = next((name.strip() for name in authors if name and name.strip()), "")
    if first.count(",") == 1:
        last, given = (part.strip() for part in first.split(","))
        if last and given and not re.fullmatch(r"(?i)(jr|sr|ii|iii|iv)\.?", given):
            first = f"{given} {last}"
    return first or UNKNOWN_AUTHOR


def padded(position: float | None) -> str:
    """A place in a series as 01, 02, 01.5, 12, 100."""
    if position is None:
        return ""
    whole, fraction = divmod(round(position, 2), 1)
    text = f"{int(whole):02d}"
    return text + (f".{round(fraction * 100):02d}".rstrip("0")) if fraction else text


def render(template: str, values: Mapping[str, str]) -> list[str]:
    """The folder components a template names, in order. A segment whose tokens are all empty is left out."""
    folders: list[str] = []
    for segment in template.split("/"):
        used = _TOKEN.findall(segment)
        text = _TOKEN.sub(lambda match: values.get(match.group(1), ""), segment)
        text = _EMPTY_BRACKETS.sub("", text)
        text = re.sub(r"\s+", " ", text).strip(" -_,.")
        if text or not used:
            folders.append(component(text or segment))
    return folders or [component(values.get("Title", "") or UNKNOWN_AUTHOR)]


def file_name(title: str, author: str, extension: str) -> str:
    """An ebook's file name, "Title - Author.ext", capped so the whole name stays within the limit."""
    suffix = f".{extension.lower()}"
    stem = component(f"{title} - {author}", COMPONENT_BYTES - len(suffix.encode()))
    return stem + suffix


def sibling_names(base: str, *, narrator: str = "", year: str = "", format: str = "") -> list[str]:
    """Names to try for a second copy of a media, in the spec's order: narrator, then year, then format, then pairs,
    then all three. Only attempts that have what they need are offered."""
    available = [value for value in (narrator, year, format) if value]
    names: list[str] = []
    for size in range(1, len(available) + 1):
        for chosen in combinations(available, size):
            name = component(f"{base} ({', '.join(chosen)})")
            if name not in names:
                names.append(name)
    return names


def free_name(names: Iterable[str], taken: Iterable[str]) -> str | None:
    """The first of ``names`` no existing name matches, comparing without regard to case; ``None`` if all are taken."""
    used = {name.casefold() for name in taken}
    return next((name for name in names if name.casefold() not in used), None)


__all__ = ["COMPONENT_BYTES", "REPLACEMENT", "UNKNOWN_AUTHOR", "author_folder", "cap", "component", "file_name",
           "free_name", "padded", "render", "sibling_names"]
