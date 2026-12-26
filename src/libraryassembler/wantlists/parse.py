"""Reading what a person gives a want list: pasted lines, or a CSV (spec 4.7, #215).

Pure functions, no database. A line may be ``Title - Author``, ``Author - Title``, ``Title by Author``, a bare ISBN or
ASIN, a URL, or just a title. Which side of a dash is the author is decided **for the whole list** from the lines that
make it clear (a person's name looks like two to four capitalised words, or ``Surname, Given``), and a line that stays
unclear is read the way the list leans and keeps the other reading as an alternative, so a person can see it. A row
that cannot be read is **kept with the reason**, never dropped. Nothing here looks anything up: a title is a claim, and
whether it is a book is for matching to say.

A CSV is read with the delimiter it uses (comma, semicolon or tab), each column given a role (title, author, ISBN, ASIN,
URL, ignore) guessed from its header and changeable by the person at the mapping step.
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from ..library import identifiers
from ..refusal import Refusal

#: The most lines or rows one list takes, and the most text.
MAX_ENTRIES = 5000
MAX_BYTES = 2 * 1024 * 1024

ROLES = ("title", "author", "isbn", "asin", "url", "ignore")
#: Header text (lower case, spaces and punctuation as single spaces) to the role it names.
HEADERS = {
    "title": "title", "book": "title", "book title": "title", "name": "title",
    "author": "author", "authors": "author", "author name": "author", "writer": "author", "by": "author",
    "isbn": "isbn", "isbn13": "isbn", "isbn 13": "isbn", "isbn10": "isbn", "isbn 10": "isbn",
    "asin": "asin", "audible asin": "asin",
    "url": "url", "link": "url", "audible url": "url", "audible link": "url",
}
_DASH = re.compile(r"\s+[-–—]\s+")
_BY = re.compile(r"\s+by\s+", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+")
_ASIN = re.compile(r"^B[0-9A-Z]{9}$")
_ASIN_IN_URL = re.compile(r"(?:/dp/|/gp/product/|/pd/[^/]+/|/pd/)(B[0-9A-Z]{9})(?:[/?#]|$)", re.IGNORECASE)
_PARTICLES = {"de", "da", "do", "van", "von", "der", "den", "la", "le", "di", "du", "bin", "ibn", "al", "el", "st",
              "mc"}


@dataclass(frozen=True, slots=True)
class Parsed:
    """One line or row, read. ``problem`` is set (and nothing else matters) when it could not be."""

    raw: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    isbn: str | None = None
    asin: str | None = None
    problem: str | None = None
    #: The other way a dashed line could be read: ``(title, authors)``. Offered, never used.
    alternative: tuple[str, tuple[str, ...]] | None = None


@dataclass(frozen=True, slots=True)
class CsvTable:
    delimiter: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


# --- cleaning ---------------------------------------------------------------------------------------------------------


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(" ", " ")).strip().strip("\"'“”‘’").strip()


def split_authors(text: str) -> tuple[str, ...]:
    """Author names from ``A; B``, ``A and B`` or ``A & B``. ``Surname, Given`` is one name and is left alone."""
    names: list[str] = []
    for part in re.split(r"\s*;\s*|\s+(?:and|&)\s+", text):
        name = _tidy(part)
        if name and name.casefold() not in {existing.casefold() for existing in names}:
            names.append(name)
    return tuple(names)


def looks_like_name(text: str) -> bool:
    """Whether text reads as a person's name (or several joined by ``and``, ``&`` or ``;``): ``Brandon Sanderson``,
    ``J. R. R. Tolkien``, ``Le Guin, Ursula K.``."""
    names = split_authors(text)
    if len(names) > 1:
        return all(looks_like_name(name) for name in names)
    words = text.replace(",", " ").split()
    if words and words[0].casefold() in ("the", "a", "an"):
        return False  # a title, not a person
    if not 2 <= len(words) <= 5 or any(char.isdigit() for char in text):
        return False
    capitalised = [word for word in words if word[:1].isupper() or word.casefold().rstrip(".") in _PARTICLES]
    return len(capitalised) == len(words) and not text.isupper() or (
        len(words) == 2 and all(word[:1].isupper() for word in words))


# --- one line ---------------------------------------------------------------------------------------------------------


def _from_url(raw: str) -> Parsed:
    parts = urlsplit(raw)
    host, path = (parts.hostname or "").casefold(), unquote(parts.path)
    found = _ASIN_IN_URL.search(path + ("?" if parts.query else "") + "")
    if found and (host.endswith("audible.com") or ".audible." in f".{host}" or ".amazon." in f".{host}"
                  or host.startswith("audible.") or host.startswith("amazon.")):
        return Parsed(raw, asin=found.group(1).upper())
    isbn = re.search(r"/isbn/([0-9Xx-]{10,17})", path) if host.endswith("openlibrary.org") else None
    if isbn:
        try:
            return Parsed(raw, isbn=identifiers.normalise("isbn", isbn.group(1))[1])
        except Refusal:
            return Parsed(raw, problem="has an ISBN in its address that is not valid")
    return Parsed(raw, problem="is an address the library cannot read: it takes Audible and Amazon addresses with an "
                               "ASIN and Open Library /isbn/ addresses. Paste the ISBN or ASIN instead")


def _identifier(raw: str) -> Parsed | None:
    """A line that is only an ISBN or an ASIN, or ``None``."""
    token = raw.strip()
    squeezed = re.sub(r"[\s-]", "", token)
    if re.fullmatch(r"(?:ISBN[:\s-]*)?[0-9][0-9\s-]{8,16}[0-9Xx]", token, re.IGNORECASE):
        squeezed = re.sub(r"^ISBN[:\s-]*", "", token, flags=re.IGNORECASE)
        try:
            return Parsed(raw, isbn=identifiers.normalise("isbn", squeezed)[1])
        except Refusal:
            return Parsed(raw, problem="looks like an ISBN but is not a valid ISBN-10 or ISBN-13 (check the digits)")
    if " " not in token and _ASIN.match(token.upper()) and any(char.isdigit() for char in token):
        return Parsed(raw, asin=token.upper())
    return None


def _sides(text: str) -> tuple[str, str] | None:
    parts = _DASH.split(text, maxsplit=1)
    return (_tidy(parts[0]), _tidy(parts[1])) if len(parts) == 2 and all(_tidy(part) for part in parts) else None


def _name_score(text: str) -> float:
    """How much text reads as an author: a full name is 2, one capitalised word (a surname, or a one-word title) is
    half, anything else is 0."""
    if looks_like_name(text):
        return 2.0
    words = text.split()
    return 0.5 if len(words) == 1 and words[0][:1].isupper() and words[0].casefold() not in ("the", "a", "an") else 0.0


def _decided(left: str, right: str) -> str | None:
    """``title-author`` or ``author-title`` when one side is clearly a name and the other clearly is not."""
    gap = _name_score(right) - _name_score(left)
    return "title-author" if gap >= 1.5 else "author-title" if gap <= -1.5 else None


def _lean(lines: Sequence[str]) -> str:
    """For a list of dashed lines, which reading it leans to: ``title-author`` (the default) or ``author-title``."""
    votes = {"title-author": 0, "author-title": 0}
    for text in lines:
        sides = _sides(text)
        if sides is None:
            continue
        decided = _decided(*sides)
        if decided:
            votes[decided] += 1
    return "author-title" if votes["author-title"] > votes["title-author"] else "title-author"


def parse_line(raw: str, lean: str = "title-author") -> Parsed:
    """One pasted line, read. ``lean`` says which way a dashed line that is unclear is read."""
    text = _tidy(_BULLET.sub("", raw))
    if not text:
        return Parsed(raw, problem="is empty")
    if re.match(r"https?://", text, re.IGNORECASE):
        return _from_url(text)
    found = _identifier(text)
    if found is not None:
        return Parsed(raw, isbn=found.isbn, asin=found.asin, problem=found.problem)
    by = _BY.split(text, maxsplit=1) if not _sides(text) else None
    if by and len(by) == 2 and _tidy(by[0]) and _tidy(by[1]):
        return Parsed(raw, title=_tidy(by[0]), authors=split_authors(by[1]))
    sides = _sides(text)
    if sides is not None:
        left, right = sides
        as_title_author = (left, split_authors(right))
        as_author_title = (right, split_authors(left))
        decided = _decided(left, right)
        way = decided or lean
        reading, other = (as_title_author, as_author_title) if way == "title-author" else (
            as_author_title, as_title_author)
        unclear = decided is None
        return Parsed(raw, title=reading[0], authors=reading[1], alternative=other if unclear else None)
    return Parsed(raw, title=text)


def parse_lines(text: str) -> list[Parsed]:
    """Every non-blank line of pasted text, in order. Refuses (``wantlist_empty``, ``wantlist_too_big``)."""
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        raise Refusal("wantlist_too_big", {"what": "text", "maximum": f"{MAX_BYTES // 1024 // 1024} MB"})
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise Refusal("wantlist_empty")
    if len(lines) > MAX_ENTRIES:
        raise Refusal("wantlist_too_big", {"what": f"{len(lines)} lines", "maximum": f"{MAX_ENTRIES} lines"})
    lean = _lean([_tidy(_BULLET.sub("", line)) for line in lines])
    return [parse_line(line, lean) for line in lines]


# --- CSV --------------------------------------------------------------------------------------------------------------


def read_csv(data: str | bytes) -> CsvTable:
    """A CSV's delimiter, headers and rows. Refuses (``wantlist_csv_unreadable``, ``wantlist_too_big``)."""
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            raise Refusal("wantlist_too_big", {"what": "file", "maximum": f"{MAX_BYTES // 1024 // 1024} MB"})
        try:
            data = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            data = data.decode("latin-1")
    sample = data[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = max(",;\t", key=sample.count) if any(mark in sample for mark in ",;\t") else ","
    try:
        rows = [tuple(_tidy(cell) for cell in row) for row in csv.reader(io.StringIO(data), delimiter=delimiter)
                if any(cell.strip() for cell in row)]
    except csv.Error as error:
        raise Refusal("wantlist_csv_unreadable", {"problem": str(error)[:100]}) from None
    if len(rows) < 2:
        raise Refusal("wantlist_csv_unreadable", {"problem": "it needs a header row and at least one row of books"})
    if len(rows) - 1 > MAX_ENTRIES:
        raise Refusal("wantlist_too_big", {"what": f"{len(rows) - 1} rows", "maximum": f"{MAX_ENTRIES} rows"})
    width = len(rows[0])
    return CsvTable(delimiter, rows[0], tuple(row + ("",) * (width - len(row)) for row in rows[1:]))


def to_csv(table: CsvTable) -> str:
    """The table again as CSV text, for the mapping step to carry to the next request."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=table.delimiter)
    writer.writerow(table.headers)
    writer.writerows(table.rows)
    return out.getvalue()


def guess_mapping(headers: Iterable[str]) -> list[str]:
    """A role for each column from its header; a column with an unknown header is ignored, and a role is given to the
    first column that names it only."""
    taken: set[str] = set()
    roles: list[str] = []
    for header in headers:
        role = HEADERS.get(re.sub(r"[^a-z0-9]+", " ", header.casefold()).strip(), "ignore")
        if role != "ignore" and role in taken:
            role = "ignore"
        taken.add(role)
        roles.append(role)
    return roles


def mapping_is_usable(roles: Sequence[str]) -> bool:
    return any(role in ("title", "isbn", "asin", "url") for role in roles)


def from_csv(table: CsvTable, roles: Sequence[str]) -> list[Parsed]:
    """The rows of a table read by the roles chosen for its columns. Refuses (``wantlist_csv_mapping``) when the
    roles name no column that could identify a book."""
    if len(roles) != len(table.headers) or any(role not in ROLES for role in roles):
        raise Refusal("wantlist_csv_mapping", {"problem": "needs one role for each column"})
    if not mapping_is_usable(roles):
        raise Refusal("wantlist_csv_mapping", {"problem": "needs a column for the title, ISBN, ASIN or URL"})
    out: list[Parsed] = []
    for row in table.rows:
        cells: dict[str, list[str]] = {}
        for role, cell in zip(roles, row):
            if role != "ignore" and cell:
                cells.setdefault(role, []).append(cell)
        raw = table.delimiter.join(row)
        title = " ".join(cells.get("title", [])) or None
        authors = split_authors("; ".join(cells.get("author", [])))
        isbn = asin = None
        problem = None
        if "isbn" in cells:
            found = _identifier(cells["isbn"][0])
            if found is None or found.isbn is None:
                problem = found.problem if found and found.problem else "has an ISBN column that is not an ISBN"
            else:
                isbn = found.isbn
        if "asin" in cells and problem is None:
            token = cells["asin"][0].upper().strip()
            if _ASIN.match(token) and any(char.isdigit() for char in token):
                asin = token
            else:
                problem = "has an ASIN column that is not an ASIN (10 letters and digits, starting with B)"
        if "url" in cells and problem is None:
            from_url = _from_url(cells["url"][0])
            if from_url.problem:
                problem = None if (title or isbn or asin) else from_url.problem
            else:
                isbn, asin = isbn or from_url.isbn, asin or from_url.asin
        if problem is None and not (title or isbn or asin):
            problem = "has nothing to go on: no title, ISBN or ASIN"
        out.append(Parsed(raw, title=title, authors=authors, isbn=isbn, asin=asin, problem=problem))
    return out


__all__ = ["CsvTable", "HEADERS", "MAX_BYTES", "MAX_ENTRIES", "Parsed", "ROLES", "from_csv", "guess_mapping",
           "looks_like_name", "mapping_is_usable", "parse_line", "parse_lines", "read_csv", "split_authors", "to_csv"]
