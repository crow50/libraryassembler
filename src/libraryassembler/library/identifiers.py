"""The names a media is known by, each in one normal form (spec 3: identifier, #134).

``normalise`` turns what a person typed or a provider sent into the one text the database stores and compares, or
refuses it with a reason. An ISBN is always kept as ISBN-13 without hyphens, so the ISBN-10 on the back of an old
paperback and the ISBN-13 a provider returns for it are one identifier.
"""
from __future__ import annotations

import re
from enum import StrEnum

from ..refusal import Refusal


class Scheme(StrEnum):
    """The closed set of identifier schemes. A provider's id is a scheme of its own."""

    ISBN = "isbn"
    ASIN = "asin"
    OPENLIBRARY = "openlibrary"  # an Open Library work id, such as OL45883W
    HARDCOVER = "hardcover"  # a Hardcover book id


_ASIN = re.compile(r"[0-9A-Z]{10}")
_OPENLIBRARY = re.compile(r"OL[0-9]{1,12}[WM]")
_HARDCOVER = re.compile(r"[0-9a-z][0-9a-z_-]{0,63}")


def _refuse(scheme: Scheme, value: str, problem: str) -> Refusal:
    return Refusal("identifier_invalid",
                   {"scheme": scheme.value, "value": value[:60] or "(nothing)", "problem": problem})


def _scheme(scheme: str, value: str) -> Scheme:
    try:
        return Scheme(str(scheme).strip().lower())
    except ValueError:
        known = ", ".join(s.value for s in Scheme)
        problem = f"has a scheme the library does not know; the schemes are {known}"
        raise Refusal("identifier_invalid", {"scheme": str(scheme)[:20] or "(blank)",
                                             "value": value[:60] or "(nothing)", "problem": problem}) from None


def isbn13(digits: str) -> str | None:
    """The ISBN-13 for ``digits`` (10 or 13 characters, no hyphens), or ``None`` if the check digit is wrong."""
    if len(digits) == 10 and re.fullmatch(r"[0-9]{9}[0-9X]", digits):
        total = sum((10 - position) * (10 if char == "X" else int(char)) for position, char in enumerate(digits))
        if total % 11:
            return None
        body = "978" + digits[:9]
    elif len(digits) == 13 and digits.isdigit() and digits[:3] in ("978", "979"):
        body = digits[:12]
    else:
        return None
    check = (10 - sum(int(char) * (3 if position % 2 else 1) for position, char in enumerate(body)) % 10) % 10
    full = body + str(check)
    return full if len(digits) == 10 or full == digits else None


def normalise(scheme: str, value: str) -> tuple[str, str]:
    """``(scheme, value)`` in normal form, or a ``Refusal`` (``identifier_invalid``) that says what is wrong."""
    text = (value or "").strip()
    chosen = _scheme(scheme, text)
    if chosen is Scheme.ISBN:
        compact = re.sub(r"[\s-]", "", text).upper()
        normal = isbn13(compact)
        if normal is None:
            raise _refuse(chosen, text, "is not a valid ISBN-10 or ISBN-13 (check the digits)")
        return chosen.value, normal
    if chosen is Scheme.ASIN:
        normal = text.upper()
        if not _ASIN.fullmatch(normal):
            raise _refuse(chosen, text, "is not 10 letters and digits")
        return chosen.value, normal
    if chosen is Scheme.OPENLIBRARY:
        normal = text.upper()
        if not _OPENLIBRARY.fullmatch(normal):
            raise _refuse(chosen, text, "does not look like an Open Library id such as OL45883W")
        return chosen.value, normal
    normal = text.lower()
    if not _HARDCOVER.fullmatch(normal):
        raise _refuse(chosen, text, "is not a Hardcover id")
    return chosen.value, normal


__all__ = ["Scheme", "isbn13", "normalise"]
