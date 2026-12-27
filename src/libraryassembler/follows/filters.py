"""What an author follow keeps of the list a provider gives for an author (#244, docs/research/follows-sources.md).

Open Library lists an author's works with translations, sets, signed or carton copies and several works for one
book. Only the author's own works, in the household's language, one for each book, are kept; the rest is kept apart
with the reason, shown, and never wanted by itself.
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from ..finding.search import is_collection
from ..library.names import author_keys, key_of, main_title
from ..metadata.providers import Record

#: A household language, as the setting names it, and the code a provider uses.
LANGUAGE_CODES = {"english": "eng", "spanish": "spa", "french": "fre", "german": "ger", "italian": "ita",
                  "portuguese": "por", "dutch": "dut", "russian": "rus", "japanese": "jpn", "chinese": "chi",
                  "swedish": "swe", "polish": "pol"}
_BULK = re.compile(r"\b(signed|carton|copies|limited edition|proof|advance reader|arc|sampler|excerpt)\b",
                   re.IGNORECASE)


def language_code(setting: str) -> str | None:
    """The provider's code for the household language, or ``None`` when it is not one the library knows."""
    return LANGUAGE_CODES.get((setting or "").strip().casefold())


def identity(record: Record) -> str:
    """What names a book across works: its main title and first author, in comparing form."""
    first = record.authors[0] if record.authors else ""
    return f"{key_of(main_title(record.title))}|{key_of(first)}"


def reason_to_exclude(record: Record, author: str, language: str | None) -> str | None:
    """Why an author follow leaves this work out, or ``None`` to keep it."""
    if author_keys([author]) and not author_keys([author]) & author_keys(record.authors):
        return "it is not credited to this author"
    if is_collection(record.title):
        return "it is a collection, not one book"
    if "/" in record.title:
        return "it is a translation or a two-language edition"
    if _BULK.search(record.title):
        return "it is a signed, bulk or sample listing"
    if language and record.languages and language not in record.languages:
        return "it is not in the household's language"
    return None


def keep(records: Sequence[Record], author: str, language: str | None
         ) -> tuple[list[Record], list[tuple[Record, str]]]:
    """``(kept, left_out)``: the works to follow, one for each book, and the ones left out with why. Of two works for
    one book the one with more editions is kept."""
    kept: dict[str, Record] = {}
    left: list[tuple[Record, str]] = []
    for record in records:
        if not record.work:
            continue
        why = reason_to_exclude(record, author, language)
        if why is not None:
            left.append((record, why))
            continue
        name = identity(record)
        other = kept.get(name)
        if other is None:
            kept[name] = record
        elif (record.edition_count or 0) > (other.edition_count or 0):
            left.append((other, "the same book is listed once already"))
            kept[name] = record
        else:
            left.append((record, "the same book is listed once already"))
    return list(kept.values()), left


__all__ = ["identity", "keep", "language_code", "reason_to_exclude"]
