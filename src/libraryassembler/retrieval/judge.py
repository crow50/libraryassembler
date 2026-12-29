"""Judging, choosing and blocklisting releases (spec 4.6, section 7, #202).

A release is judged only on what an indexer says about it: its name, category, size and attributes. Until the household
has collected a sample of real release names (spec slice 8's first task) the rule for **what a name is** is the spec's
conservative one: accept only a name that carries the media's title as a whole run of words **and** one of its authors'
surnames, with nothing before or after the title that could belong to a different book ("Dune" is not "Children of Dune"
or "Dune Messiah"); anything unclear is skipped as ambiguous, never guessed. A forced pick (a person choosing a release
by hand) may override every rule except that it still gets post-download verification (a later ticket).

The judgement is pure: ``judge`` takes the facts it needs and returns ``None`` (accepted) or a ``Rejection`` with a
reason code and details from the closed list (``reasons.py``). ``evaluate`` judges a list of candidates and ranks the
accepted ones; ``choose`` is the first of them.

**Choosing** (spec 4.6): a release that meets a stated edition constraint beats one that says nothing; then the
highest on the kind's ordered format list (a format not on it ranks below every listed one, and a name that states no
format ranks just above those), then the indexer's priority (the lowest number first), then more seeders for a
torrent.

**Edition constraints** (spec 3): ISBN, ASIN and narrator are strong, year and publisher weak. A name that states a
strong field in conflict with the constraint is rejected; one that states it equal meets it; weak fields only help
rank.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import reasons
from ..library import identifiers
from ..library.kinds import MediaKind
from ..library.names import key_of, main_title
from ..members.service import Acting
from ..provenance import recording
from ..provenance.recording import NewEntity
from ..provenance.vocabulary import ActivityKind, ActivityOutcome, EntityKind
from ..refusal import Refusal
from .indexers import Candidate
from .models import BlocklistEntry, Indexer, Release

EBOOK_FORMATS = ("epub", "azw3", "mobi", "pdf", "azw", "fb2", "djvu", "cbz", "cbr", "txt", "lit", "rtf")
AUDIO_FORMATS = ("m4b", "mp3", "m4a", "flac", "ogg", "aac", "opus", "wma")
#: What a plausible release weighs, by kind (bytes). Outside it the size is rejected as implausible.
SIZE_RANGE = {MediaKind.BOOK: (10 * 1024, 300 * 1024 ** 2), MediaKind.AUDIOBOOK: (20 * 1024 ** 2, 8 * 1024 ** 3)}
#: Words that may stand next to a title in a release name without making it another book.
# Words like book, books, complete, volume and part are not here on purpose: "Dune (Books 1-6)" is a bundle, not
# "Dune", and a name that says so is skipped as ambiguous.
NOISE = frozenset("""by a an and ebook ebooks audiobook audiobooks audio unabridged abridged retail
    version edition new revised illustrated ed read narrated narrator
    azw flac aac ogg kbps kbit bitrate stereo mono rip scan scanned ocr proper repack internal oneshot
    english eng us uk isbn asin""".split()) | frozenset(EBOOK_FORMATS + AUDIO_FORMATS)
_NARRATED = ("narrated", "read", "performed")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_YEAR = re.compile(r"^(1[5-9]|20)\d\d$")


# --- what a name says -----------------------------------------------------------------------------------------------


_GROUP = re.compile(r"^(?P<head>.*\b(?:%s)\b[^-]*)-[A-Za-z0-9]{2,20}$" % "|".join(EBOOK_FORMATS + AUDIO_FORMATS),
                    re.IGNORECASE)


def without_group(name: str) -> str:
    """A name without the release group's tag, the ``-GRP`` that follows the format (``...EPUB-GRP``)."""
    found = _GROUP.match(name.strip())
    return found.group("head") if found else name


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold().replace("&", " and "))
    return "".join(char for char in folded if not unicodedata.combining(char))


def words(text: str) -> list[str]:
    """A release name or title as lower-case words: dots, dashes, underscores and brackets are all spaces."""
    return _WORD.findall(_normalize(text))


def _without_the(tokens: Iterable[str]) -> list[str]:
    return [token for token in tokens if token != "the"]


def stated_format(name: str) -> str | None:
    """The file format a release name states (epub, m4b...), or ``None``."""
    found = [token for token in words(name) if token in EBOOK_FORMATS or token in AUDIO_FORMATS]
    return found[-1] if found else None


def stated_kind(candidate: Candidate) -> MediaKind | None:
    """The kind a candidate says it is: from its categories first, else from the format its name states."""
    audio = any(3000 <= number < 4000 for number in candidate.categories)
    book = any(7000 <= number < 8000 for number in candidate.categories)
    if audio != book:
        return MediaKind.AUDIOBOOK if audio else MediaKind.BOOK
    if audio and book:
        return None
    fmt = stated_format(candidate.title)
    if fmt in AUDIO_FORMATS or "audiobook" in words(candidate.title):
        return MediaKind.AUDIOBOOK
    if fmt in EBOOK_FORMATS:
        return MediaKind.BOOK
    return None


def _surnames(authors: Sequence[str]) -> set[str]:
    return {parts[-1] for parts in (words(name) for name in authors) if parts}


def _author_tokens(authors: Sequence[str]) -> set[str]:
    return {token for name in authors for token in words(name)}


@dataclass(frozen=True, slots=True)
class SeriesPlace:
    """A series a media belongs to and, when known, its place in it."""

    name: str
    position: float | None = None


@dataclass(frozen=True, slots=True)
class Name:
    """How a release name matches a media: ``confident`` is the only verdict that lets it through."""

    verdict: str  # confident, ambiguous or mismatch
    why: str = ""


_ASIN_WORD = re.compile(r"^b0[0-9a-z]{8}$")
_ISBN_RE = re.compile(r"(?<![0-9])(97[89][- ]?[0-9][0-9 -]{8,13}[0-9]|[0-9]{9}[0-9Xx])(?![0-9])")
_BITRATE_RE = re.compile(r"\b\d{2,4}\s*(?:kbps|kbit)\b", re.IGNORECASE)
_BOOK_RANGE_RE = re.compile(
    r"(?:^|[\s(\[,._-])((?:books?|bk\.?|vol(?:ume)?s?\.?)\s*|#\s*)?(\d+)\s*(?:-|–|—|to|through|and)\s*(\d+)\b",
    re.IGNORECASE,
)
_PARENS_RE = re.compile(r"\(([^()]+)\)|\[([^\[\]]+)\]")
_SERIES_LABEL = r"(?:book|bk\.?|vol(?:ume)?\.?|no\.?|number|#)"
_PLURAL_LABEL = r"(?:books|vols\.?|volumes)"
_LABEL_WORDS = frozenset("book bk vol volume no number".split())
_PAREN_SERIES_NUM_RE = re.compile(
    r"^(?P<series>.+?)(?:[\s._,:\-]+(?:book|bk\.?|vol(?:ume)?\.?|no\.?|number)[\s._,:\-]*"
    r"|[\s._,:\-]*#\s*|[\s._,:\-]+)(?P<num>\d+(?:\.\d+)?)(?:[\s._,:\-]+of[\s._,:\-]+\d+)?$",
    re.IGNORECASE,
)
_PAREN_NUM_OF_SERIES_RE = re.compile(
    r"^(?:book|bk\.?|vol(?:ume)?\.?|no\.?|number|#)\s*(?P<num>\d+(?:\.\d+)?)"
    r"[\s._,:\-]+(?:of|in)[\s._,:\-]+(?P<series>.+)$",
    re.IGNORECASE,
)
_TRAILING_YEAR_RE = re.compile(r"[\s,._-]+(?:1[5-9]|20)\d\d$")
_DISALLOWED_IN_TAG = frozenset(
    "books volumes vols complete collection omnibus boxed box trilogy duology quartet quintet "
    "anthology set pack packs bundle bundles part parts prelude prequel sequel companion "
    "guide summary workbook excerpt sample".split())


def _without_isbns(text: str) -> str:
    def _drop(match: re.Match[str]) -> str:
        digits = re.sub(r"[ -]", "", match.group(1)).upper()
        return " " if len(digits) in (10, 13) and identifiers.isbn13(digits) else match.group(0)
    return _ISBN_RE.sub(_drop, text)


def _without_bitrates(text: str) -> str:
    return _BITRATE_RE.sub(" ", text)


def _without_narrator(tokens: list[str]) -> list[str]:
    """The words of "narrated by Michael Kramer" taken out: up to three words after it that are not noise or a year."""
    kept: list[str] = []
    index = 0
    while index < len(tokens):
        if tokens[index] in _NARRATED and index + 1 < len(tokens) and tokens[index + 1] == "by":
            index += 2
            taken = 0
            while index < len(tokens) and taken < 3 and tokens[index] not in NOISE and not _YEAR.match(tokens[index]):
                index, taken = index + 1, taken + 1
            continue
        kept.append(tokens[index])
        index += 1
    return kept


def _same_position(found: float, expected: float) -> bool:
    return abs(found - expected) < 1e-6


def _fmt_pos(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:g}"


def _has_book_range(text: str) -> bool:
    for match in _BOOK_RANGE_RE.finditer(text):
        start, end = int(match.group(2)), int(match.group(3))
        if not _YEAR.match(match.group(3)) and 0 <= start < end <= 99:
            return True
    return False


def _find_title_spans(cleaned: str, wanted: Sequence[str]) -> list[tuple[int, int]]:
    """Character ``(start, end)`` spans in ``cleaned`` whose non-"the" words equal ``wanted``."""
    spans = [(match.group(0), match.start(), match.end())
             for match in _WORD.finditer(cleaned) if match.group(0) != "the"]
    length = len(wanted)
    if not length or len(spans) < length:
        return []
    return [(spans[index][1], spans[index + length - 1][2])
            for index in range(len(spans) - length + 1)
            if [word for word, _, _ in spans[index:index + length]] == list(wanted)]


def _series_regex(series_words: Sequence[str]) -> str:
    joined = r"(?:[\s._,:\-/]+(?:the[\s._,:\-/]+)?|\s+)".join(re.escape(word) for word in series_words)
    return rf"(?:the[\s._,:\-/]+)?{joined}"


def _strip_known_series(text: str, memberships: Sequence[SeriesPlace]) -> tuple[str, str | None]:
    """Remove mentions of the media's own series (with an agreeing place, or none). Returns a reason on conflict."""
    ordered = sorted(memberships, key=lambda place: len(_without_the(words(place.name))), reverse=True)
    for place in ordered:
        series_words = _without_the(words(place.name))
        if not series_words:
            continue
        pat = _series_regex(series_words)
        # 1. A range attached to the series ("The Expanse Books 1-3", "The Expanse 1-3") is never a single book.
        range_re = re.compile(
            rf"(?<![^\W_]){pat}(?:[\s._,:\-]+series)?[\s._,:\-]*"
            rf"(?:(?:{_PLURAL_LABEL}|{_SERIES_LABEL})[\s._,:\-]*)?"
            rf"(\d+)\s*(?:-|–|—|to|through|and)\s*(\d+)(?![^\W_])",
            re.IGNORECASE,
        )
        for match in range_re.finditer(text):
            start, end = int(match.group(1)), int(match.group(2))
            if not _YEAR.match(match.group(2)) and 0 <= start < end <= 99:
                return text, "it names a range of books, not a single book"

        # 2. "Book 2 of The Expanse" / "The Expanse Book 2" / "The Expanse #2" / "The Expanse 02".
        patterns = (
            (re.compile(
                rf"(?<![^\W_]){_SERIES_LABEL}\s*(\d+(?:\.\d+)?)[\s._,:\-]+(?:of|in)"
                rf"[\s._,:\-]+{pat}(?:[\s._,:\-]+series)?(?![^\W_])",
                re.IGNORECASE,
            ), True),
            (re.compile(
                rf"(?<![^\W_]){pat}(?:[\s._,:\-]+series)?[\s._,:\-]*{_SERIES_LABEL}\s*(\d+(?:\.\d+)?)"
                rf"(?:[\s._,:\-]+of[\s._,:\-]+\d+)?(?![^\W_])",
                re.IGNORECASE,
            ), True),
            (re.compile(
                rf"(?<![^\W_]){pat}[\s._,:\-]+(\d+(?:\.\d+)?)(?![^\W_])",
                re.IGNORECASE,
            ), False),
        )
        conflict: str | None = None
        for regex, labeled in patterns:
            def _replace(match: re.Match[str], _labeled: bool = labeled, _place: SeriesPlace = place) -> str:
                nonlocal conflict
                raw_num = match.group(1)
                num = float(raw_num)
                if not _labeled and (_YEAR.match(raw_num) or num > 999):
                    return match.group(0)
                if _place.position is not None and not _same_position(num, _place.position):
                    conflict = f"it says book {_fmt_pos(num)} of “{_place.name}”, not book {_fmt_pos(_place.position)}"
                    return match.group(0)
                return " "

            text = regex.sub(_replace, text)
            if conflict is not None:
                return text, conflict

        # 3. The series name on its own as a standalone segment, e.g. "(The Expanse)" or "The Expanse - ...".
        # Never strip a bare series name when other words sit beside it inside the same parenthetical (such as
        # "(Dune Messiah Book 2)"), or those extra words would be mistaken for an unrelated series tag.
        bare_parens = re.compile(rf"\(\s*{pat}\s*\)|\[\s*{pat}\s*\]", re.IGNORECASE)
        text = bare_parens.sub(" ", text)
        bare_seg = re.compile(rf"(?:^|(?<=[-|]))\s*{pat}\s*(?=$|[-|(\[])", re.IGNORECASE)
        text = bare_seg.sub(" ", text)
    return text, None


def _subsequence(needle: Sequence[str], haystack: Sequence[str]) -> bool:
    span = len(needle)
    return bool(span) and any(haystack[i:i + span] == list(needle) for i in range(len(haystack) - span + 1))


def _strip_trailing_series_tag(after_text: str, title_words: Sequence[str], known: set[str],
                               memberships: Sequence[SeriesPlace]) -> tuple[str, str | None]:
    """Allow a trailing parenthetical or bracketed single-book series tag such as ``(The Expanse Book 2)``.

    When the media has known ``memberships``, only strip a tag whose series words belong to one of those series (and
    agree on position). When no series is recorded yet, allow a trailing ``(Series Book N)`` tag unless it embeds the
    media's own title with extra words or a later book number (such as ``(Dune Messiah Book 2)`` for ``Dune``).
    """
    conflict: str | None = None

    def _replace(match: re.Match[str]) -> str:
        nonlocal conflict
        inner = (match.group(1) or match.group(2)).strip()
        if not inner:
            return match.group(0)
        if _has_book_range(inner):
            conflict = "it names a range of books, not a single book"
            return match.group(0)
        trimmed = _TRAILING_YEAR_RE.sub("", inner).strip()
        parsed = _PAREN_NUM_OF_SERIES_RE.match(trimmed) or _PAREN_SERIES_NUM_RE.match(trimmed)
        if not parsed:
            return match.group(0)
        raw_num = parsed.group("num")
        num = float(raw_num)
        if _YEAR.match(raw_num) or num > 999:
            return match.group(0)
        series_tokens = _without_the(words(parsed.group("series")))
        if not series_tokens or any(token in _DISALLOWED_IN_TAG for token in series_tokens):
            return match.group(0)
        meaningful = [token for token in series_tokens
                      if token not in NOISE and token not in _LABEL_WORDS and token != "series"
                      and token not in known and not token.isdigit()]
        if not meaningful:
            return match.group(0)
        if memberships:
            meaningful_set = set(meaningful)
            for place in memberships:
                place_tokens = set(_without_the(words(place.name))) - NOISE - {"series"}
                if not (place_tokens & meaningful_set):
                    continue
                if place.position is not None and not _same_position(num, place.position):
                    conflict = f"it says book {_fmt_pos(num)} of “{place.name}”, not book {_fmt_pos(place.position)}"
                    return match.group(0)
                if meaningful_set <= place_tokens:
                    return " "
            return match.group(0)
        if _subsequence(title_words, series_tokens):
            if not _same_position(num, 1.0):
                conflict = f"it says book {_fmt_pos(num)}, which may be a later book in the series"
                return match.group(0)
            if len(series_tokens) > len(title_words):
                return match.group(0)
        return " "

    cleaned = _PARENS_RE.sub(_replace, after_text)
    return cleaned, conflict


def _conflicting_other_title(cleaned: str, wanted: Sequence[str], known: set[str],
                             memberships: Sequence[SeriesPlace], other_titles: Sequence[str]) -> str | None:
    """Return another book's title by the same author if the release name carries it as a whole run of words."""
    series_runs = {tuple(_without_the(words(place.name))) for place in memberships}
    for other in other_titles:
        runs = [_without_the(words(other))]
        head = _without_the(words(main_title(other)))
        if head and head not in runs:
            runs.append(head)
        for run in runs:
            if not run or _subsequence(run, wanted) or tuple(run) in series_runs:
                continue
            if all(token in NOISE or token in known for token in run):
                continue
            if _find_title_spans(cleaned, run):
                return other
    return None


def _extra_words_why(extra: Sequence[str]) -> str:
    unique = list(dict.fromkeys(extra))
    shown = ", ".join(f"“{word}”" for word in unique[:4])
    if len(unique) > 4:
        shown += ", …"
    noun = "word" if len(unique) == 1 else "words"
    return f"extra {noun} beside the title: {shown}"


def match_name(name: str, title: str, authors: Sequence[str], *,
               memberships: Sequence[SeriesPlace] = (),
               other_titles: Sequence[str] = ()) -> Name:
    """Whether a release name is this media, by the conservative rule in the module's text."""
    cleaned = _normalize(_without_bitrates(_without_isbns(without_group(name))))
    all_tokens = _without_the(_without_narrator(_WORD.findall(cleaned)))
    wanted = _without_the(words(title))
    if not wanted or not all_tokens:
        return Name("mismatch", "no words to compare")
    spans = _find_title_spans(cleaned, wanted)
    if not spans:
        # Release names almost never carry the subtitle ("Leviathan Wakes", not "Leviathan Wakes: A Novel"): try the
        # main title, under the same rule (nothing but noise, the author and a matching series tag beside it).
        head = _without_the(words(main_title(title)))
        if head and len(head) < len(wanted):
            wanted = head
            spans = _find_title_spans(cleaned, head)
    if not spans:
        return Name("mismatch", "the title is not in the name")
    surnames, known = _surnames(authors), _author_tokens(authors)
    if not surnames:
        return Name("ambiguous", "this media has no author to check against")
    if not surnames & set(all_tokens):
        return Name("ambiguous", "no author is named in it")
    if other_titles:
        other = _conflicting_other_title(cleaned, wanted, known, memberships, other_titles)
        if other is not None:
            return Name("ambiguous", f"it also names another book by this author: “{other}”")

    best_conflict: str | None = None
    best_extra: list[str] | None = None
    for start, end in spans:
        before_text, after_text = cleaned[:start], cleaned[end:]
        if memberships:
            before_text, conflict = _strip_known_series(before_text, memberships)
            if conflict:
                best_conflict = best_conflict or conflict
                continue
            after_text, conflict = _strip_known_series(after_text, memberships)
            if conflict:
                best_conflict = best_conflict or conflict
                continue
        after_text, conflict = _strip_trailing_series_tag(after_text, wanted, known, memberships)
        if conflict:
            best_conflict = best_conflict or conflict
            continue
        if _has_book_range(before_text) or _has_book_range(after_text):
            best_conflict = best_conflict or "it names a range of books, not a single book"
            continue
        before = _without_the(_without_narrator(_WORD.findall(before_text)))
        after = _without_the(_without_narrator(_WORD.findall(after_text)))
        extra = [token for token in before + after if not _allowed(token, known)]
        if not extra:
            return Name("confident")
        if best_extra is None or len(extra) < len(best_extra):
            best_extra = extra

    if best_conflict:
        return Name("ambiguous", best_conflict)
    if best_extra:
        return Name("ambiguous", _extra_words_why(best_extra))
    return Name("ambiguous", "other words stand next to the title, so it may be another book")


#: Words that make a release name read as a bundle of a series rather than one book (#226).
BUNDLE_WORDS = frozenset(
    "series complete collection saga omnibus boxed box trilogy duology quartet quintet anthology set "
    "books volumes vols pack packs bundle bundles novels".split())
#: Words allowed alongside a bundle indicator (such as "Book Pack", "Books 1 to 9", "+ Novellas").
_BUNDLE_EXTRA = frozenset("book bk vol volume to through plus novellas stories short all full".split())
#: A bundle may weigh several books' worth: the plausible size of a release is multiplied by this.
BUNDLE_SIZE_FACTOR = 5


def match_series_bundle(name: str, series_names: Sequence[str], authors: Sequence[str]) -> str | None:
    """The wanted series this release name is a bundle of, or ``None``. The name must carry the series' name as a whole
    run of words, an author's surname, and a word or range that says it is several books ("series", "complete",
    "book pack", "books 1-9"); any other word beside them (another series, a book's title) is a reason to say no, so
    a bundle of some other series and a release that is only one book never match."""
    cleaned = _normalize(_without_bitrates(_without_isbns(without_group(name))))
    tokens = _without_the(_without_narrator(_WORD.findall(cleaned)))
    surnames, known = _surnames(authors), _author_tokens(authors)
    if not tokens or not surnames or not surnames & set(tokens):
        return None
    says_bundle = _has_book_range(cleaned) or any(token in BUNDLE_WORDS for token in tokens)
    if not says_bundle:
        return None
    for series in series_names:
        run = _without_the(words(series))
        span = len(run)
        if not run:
            continue
        for start in range(len(tokens) - span + 1):
            if tokens[start:start + span] != run:
                continue
            rest = tokens[:start] + tokens[start + span:]
            if all(_allowed(token, known) or token.isdigit() or token in BUNDLE_WORDS or token in _BUNDLE_EXTRA
                   for token in rest):
                return series
    return None


def _allowed(token: str, known: set[str]) -> bool:
    """A word that may stand beside a title: the author's name, noise, an ASIN, a year, an initial or a bitrate."""
    return (token in known or token in NOISE or bool(_ASIN_WORD.match(token)) or bool(_YEAR.match(token))
            or (len(token) == 1 and token.isalpha())
            or (len(token) <= 6 and token.endswith(("kbps", "kbit"))))


# --- edition constraints --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Constraints:
    """What a media was asked for beyond its title: strong (isbn, asin, narrator) and weak (year, publisher)."""

    isbn: str | None = None
    asin: str | None = None
    narrator: str | None = None
    language: str | None = None
    year: int | None = None
    publisher: str | None = None

    def __bool__(self) -> bool:
        return any((self.isbn, self.asin, self.narrator, self.language, self.year, self.publisher))


_NARRATOR = re.compile(
    r"(?:narrated|read|performed)\s+by\s+([^\[\]\(\)\-_]+?)(?:\s{2,}|$|\s+(?:unabridged|abridged|m4b|mp3))",
    re.IGNORECASE)


def _name_isbn(name: str) -> str | None:
    for match in _ISBN_RE.finditer(name):
        digits = re.sub(r"[ -]", "", match.group(1)).upper()
        normal = identifiers.isbn13(digits) if len(digits) in (10, 13) else None
        if normal:
            return normal
    return None


def _name_asin(name: str) -> str | None:
    match = re.search(r"\b(B0[0-9A-Z]{8})\b", name)
    return match.group(1) if match else None


def check_constraints(name: str, wanted: Constraints) -> tuple[bool, tuple[str, str, str] | None]:
    """``(meets, conflict)``: whether the name states a constraint and agrees, and the first strong field it states
    in conflict as ``(field, stated, expected)``."""
    meets = False
    if wanted.isbn:
        stated = _name_isbn(name)
        if stated is not None:
            if stated != wanted.isbn:
                return False, ("ISBN", stated, wanted.isbn)
            meets = True
    if wanted.asin:
        stated = _name_asin(name)
        if stated is not None:
            if stated != wanted.asin.upper():
                return False, ("ASIN", stated, wanted.asin)
            meets = True
    if wanted.narrator:
        found = _NARRATOR.search(name.replace(".", " ") + "  ")
        if found:
            said = " ".join(words(found.group(1)))
            if said and said != " ".join(words(wanted.narrator)):
                return False, ("narrator", found.group(1).strip(), wanted.narrator)
            meets = meets or bool(said)
    if wanted.year and str(wanted.year) in words(name):
        meets = True
    return meets, None


# --- judging --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rejection:
    """Why a release was turned down: a reason code and its details, from the closed list."""

    code: str
    details: dict[str, Any]

    @property
    def sentence(self) -> str:
        return reasons.sentence(self.code, self.details)


def _reject(code: str, **details: Any) -> Rejection:
    return Rejection(code, reasons.record(code, reasons.Outcome.RELEASE_REJECTED, details))


def blocked(session: Session, indexer_id: int | None, candidate: Candidate) -> BlocklistEntry | None:
    """The live block that names this release: by indexer and id, or by name and size from any indexer."""
    clauses = [BlocklistEntry.name_key == key_of(candidate.title)]
    if candidate.size is not None:
        clauses = [(BlocklistEntry.name_key == key_of(candidate.title)) & (BlocklistEntry.size == candidate.size)]
    if indexer_id is not None:
        clauses.append((BlocklistEntry.indexer_id == indexer_id) & (BlocklistEntry.guid == candidate.guid))
    return session.scalars(select(BlocklistEntry).where(BlocklistEntry.removed_at.is_(None), or_(*clauses))
                           .order_by(BlocklistEntry.id)).first()


def sibling_titles(session: Session, media: Any) -> list[str]:
    """Titles of other open media in the library that share an author surname with ``media``, skipping any title that
    is also the name of a series it belongs to (so ``(Mistborn Book 2)`` is not mistaken for Book 1)."""
    from sqlalchemy.orm import selectinload

    from ..library.models import Media, SeriesMembership

    surnames = _surnames(media.author_names)
    if not surnames:
        return []
    raw_surnames = {parts[-1] for name in media.author_names if (parts := _WORD.findall(name))}
    own_series = {entry.series.name_key for entry in media.series_memberships}
    clauses = [Media.authors.ilike(f"%{token}%") for token in sorted(surnames | raw_surnames)]
    rows = session.scalars(
        select(Media).where(
            Media.merged_into_id.is_(None),
            Media.id != media.id,
            Media.title_key != media.title_key,
            or_(*clauses),
        ).options(selectinload(Media.series_memberships).selectinload(SeriesMembership.series))
    ).all()
    titles: list[str] = []
    seen: set[str] = set()
    for other in rows:
        if media.work and other.work == media.work:
            continue
        if not (surnames & _surnames(other.author_names)):
            continue
        if other.title_key in own_series:
            continue
        if any(entry.series.name_key == other.title_key for entry in other.series_memberships):
            continue
        if other.title_key not in seen:
            seen.add(other.title_key)
            titles.append(other.title)
    return titles


def judge(candidate: Candidate, *, kind: MediaKind, title: str, authors: Sequence[str], formats: Sequence[str],
          constraints: Constraints | None = None, block: BlocklistEntry | None = None,
          bundle_of: str | None = None, upgrade_over: str | None = None,
          memberships: Sequence[SeriesPlace] = (), other_titles: Sequence[str] = ()) -> Rejection | None:
    """``None`` when the release may be grabbed, else why not. The first rule that fails is the reason. ``bundle_of``
    is the wanted series the release was found to be a bundle of: its name is then not held against the media's title,
    and it may be larger than one book. ``upgrade_over`` is the format of the copy that is held: the release has to
    state a format that ranks higher on the kind's list, or it is no upgrade (``release_not_an_upgrade``)."""
    if block is not None:
        return _reject("release_on_blocklist", blocked_at=block.created_at, blocked_by=block.blocked_by)
    said = stated_kind(candidate)
    if said is not None and said != kind:
        return _reject("release_wrong_kind", value=said.value, expected=kind.value)
    if candidate.password is not None and candidate.password >= 1 or "password" in words(candidate.title) \
            and "protected" in words(candidate.title):
        return _reject("release_password_protected", release_name=candidate.title)
    low, high = SIZE_RANGE[kind]
    high *= BUNDLE_SIZE_FACTOR if bundle_of else 1
    if candidate.size is not None and not low <= candidate.size <= high:
        return _reject("release_size_implausible", size=candidate.size, min_size=low, max_size=high)
    named = (match_name(candidate.title, title, authors, memberships=memberships, other_titles=other_titles)
             if not bundle_of else Name("confident"))
    if named.verdict == "mismatch":
        return _reject("release_name_mismatch", release_name=candidate.title, expected=title)
    if named.verdict == "ambiguous":
        return _reject("release_name_ambiguous", release_name=candidate.title, problem=named.why)
    fmt = stated_format(candidate.title)
    if fmt is not None and fmt not in formats and (fmt in EBOOK_FORMATS) == (kind is MediaKind.BOOK):
        return _reject("release_format_not_listed", value=fmt, kind=kind.noun, expected=list(formats))
    if upgrade_over is not None and not is_upgrade(fmt, upgrade_over, formats):
        return _reject("release_not_an_upgrade", value=fmt or "in no format it names", held=upgrade_over)
    if constraints:
        _, conflict = check_constraints(candidate.title, constraints)
        if conflict:
            return _reject("release_edition_not_met", field=conflict[0], value=conflict[1], expected=conflict[2])
    return None


@dataclass(frozen=True, slots=True)
class Judged:
    """A candidate with the verdict on it. ``rank`` orders the accepted ones, best first."""

    candidate: Candidate
    indexer: Indexer
    rejection: Rejection | None
    meets_constraints: bool = False
    format: str | None = None
    rank: tuple = field(default=())
    #: The wanted series this release is a bundle of, if that is why it was accepted.
    bundle_of: str | None = None

    @property
    def accepted(self) -> bool:
        return self.rejection is None


def format_rank(fmt: str | None, formats: Sequence[str]) -> int:
    """Position on the ordered format list; a name that states none sits just after the list, an unlisted one after."""
    if fmt is None:
        return len(formats)
    return list(formats).index(fmt) if fmt in formats else len(formats) + 1


def is_upgrade(fmt: str | None, held: str | None, formats: Sequence[str]) -> bool:
    """Whether a release in ``fmt`` is better than a held copy in ``held``: only the format counts, and a release that
    names none is not known to be better."""
    if fmt is None or fmt not in formats:
        return False
    return held is None or held not in formats or format_rank(fmt, formats) < format_rank(held, formats)


def evaluate(session: Session, found: Iterable[tuple[Indexer, Sequence[Candidate]]], *, kind: MediaKind, title: str,
             authors: Sequence[str], formats: Sequence[str], constraints: Constraints | None = None,
             series: Sequence[str] = (), upgrade_over: str | None = None,
             memberships: Sequence[SeriesPlace] = (), other_titles: Sequence[str] = ()) -> list[Judged]:
    """Judge every candidate of every indexer and rank them: accepted ones first, best first, then the rejected in the
    order they came (so interactive search lists everything, with the reason for each rejection)."""
    judged: list[Judged] = []
    for indexer, candidates in found:
        for candidate in candidates:
            block = blocked(session, indexer.id, candidate)
            bundle = None
            if series and match_name(candidate.title, title, authors, memberships=memberships,
                                     other_titles=other_titles).verdict != "confident":
                bundle = match_series_bundle(candidate.title, series, authors)
            rejection = judge(candidate, kind=kind, title=title, authors=authors, formats=formats,
                              constraints=constraints, block=block, bundle_of=bundle, upgrade_over=upgrade_over,
                              memberships=memberships, other_titles=other_titles)
            fmt = stated_format(candidate.title)
            meets = bool(constraints) and check_constraints(candidate.title, constraints)[0]
            rank = (not meets, not bundle, format_rank(fmt, formats), indexer.priority, -(candidate.seeders or 0))
            judged.append(Judged(candidate, indexer, rejection, meets, fmt, rank,
                                 bundle if rejection is None else None))
    accepted = sorted((item for item in judged if item.accepted), key=lambda item: item.rank)
    return accepted + [item for item in judged if not item.accepted]


def choose(judged: Sequence[Judged]) -> Judged | None:
    """The release to grab: the best accepted one, or ``None`` when nothing is acceptable."""
    return next((item for item in judged if item.accepted), None)


# --- releases seen ------------------------------------------------------------------------------------------------


def remember(session: Session, indexer: Indexer, candidate: Candidate, *, now: datetime | None = None) -> Release:
    """The snapshot of a candidate: made the first time it is seen, and its volatile facts kept current after."""
    when = now or datetime.now(timezone.utc)
    release = session.scalar(select(Release).where(Release.indexer_id == indexer.id, Release.guid == candidate.guid))
    if release is None:
        release = Release(indexer_id=indexer.id, guid=candidate.guid, title=candidate.title[:2000],
                          link=candidate.link, protocol=candidate.protocol, size=candidate.size,
                          categories=list(candidate.categories), published=candidate.published,
                          seeders=candidate.seeders, peers=candidate.peers, infohash=candidate.infohash,
                          password=candidate.password, minimum_ratio=candidate.minimum_ratio,
                          minimum_seed_seconds=candidate.minimum_seed_seconds, first_seen_at=when, last_seen_at=when)
        session.add(release)
    else:
        release.seeders, release.peers, release.last_seen_at = candidate.seeders, candidate.peers, when
        release.link = candidate.link
    session.flush()
    return release


# --- the blocklist ------------------------------------------------------------------------------------------------


def sentence_of(entry: BlocklistEntry) -> str:
    """Why a release is on the blocklist, in words."""
    return reasons.sentence(entry.reason_code, entry.reason_details or {})


def blocklist(session: Session, *, live_only: bool = True) -> list[BlocklistEntry]:
    statement = select(BlocklistEntry).order_by(BlocklistEntry.id.desc())
    if live_only:
        statement = statement.where(BlocklistEntry.removed_at.is_(None))
    return list(session.scalars(statement))


def block(session: Session, acting: Acting, release: Release, *, code: str, details: dict[str, Any] | None = None,
          note: str | None = None, now: datetime | None = None) -> BlocklistEntry:
    """Put a release on the blocklist, for a reason from the closed list, and record it. Blocking one that is
    blocked already changes nothing. ``code`` is ``manual_blocked_by_member`` or one of the failures that blocklist."""
    when = now or datetime.now(timezone.utc)
    existing = session.scalars(select(BlocklistEntry).where(
        BlocklistEntry.removed_at.is_(None), BlocklistEntry.indexer_id == release.indexer_id,
        BlocklistEntry.guid == release.guid)).first()
    if existing is not None:
        return existing
    who = acting.actor.responsible
    given = dict(details or {})
    if code == "manual_blocked_by_member":
        given.setdefault("member", who.name)
        if note and note.strip():
            given["note"] = note.strip()
    stored = reasons.record(code, reasons.Outcome.BLOCKLISTED, given)
    entry = BlocklistEntry(indexer_id=release.indexer_id, guid=release.guid, name_key=key_of(release.title),
                           size=release.size, release_name=release.title[:2000], reason_code=code,
                           reason_details=stored, blocked_by=who.name, created_at=when)
    session.add(entry)
    session.flush()
    recording.record(session, ActivityKind.RELEASE_BLOCKLISTED, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=when,
                     generated=[NewEntity(EntityKind.RELEASE, subject_id=str(release.id),
                                          attributes={"name": release.title, "blocked": True, "reason": code,
                                                      "blocklist_entry": entry.id})])
    return entry


def unblock(session: Session, acting: Acting, entry_id: int, *, now: datetime | None = None) -> BlocklistEntry:
    """Take a release off the blocklist by hand. The row stays, marked removed, so History can say it was there."""
    entry = session.get(BlocklistEntry, entry_id)
    if entry is None:
        raise Refusal("blocklist_entry_not_found", {"entry_id": entry_id})
    if entry.removed_at is not None:
        raise Refusal("blocklist_entry_removed", {"release_name": entry.release_name})
    when = now or datetime.now(timezone.utc)
    entry.removed_at, entry.removed_by = when, acting.actor.responsible.name
    session.flush()
    recording.record(session, ActivityKind.RELEASE_BLOCKLISTED, acting.actor, through=acting.through,
                     outcome=ActivityOutcome.SUCCEEDED, now=when,
                     cause=recording.Cause("manual_block_removed", reasons.Outcome.MANUAL,
                                           {"member": acting.actor.responsible.name}),
                     generated=[NewEntity(EntityKind.RELEASE, subject_id=f"blocklist:{entry.id}",
                                          attributes={"name": entry.release_name, "blocked": False})])
    return entry


__all__ = ["AUDIO_FORMATS", "Constraints", "EBOOK_FORMATS", "Judged", "Name", "Rejection", "SIZE_RANGE", "SeriesPlace",
           "block", "blocked", "blocklist", "check_constraints", "choose", "evaluate", "format_rank", "is_upgrade",
           "judge", "match_name", "match_series_bundle", "remember", "sibling_titles", "stated_format", "stated_kind",
           "unblock", "words"]
