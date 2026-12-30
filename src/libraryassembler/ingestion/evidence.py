"""What a file says about itself (spec 4.8, #145): read, never trusted blindly and never written back.

* An EPUB's package document (the OPF named in ``META-INF/container.xml``) or a loose ``.opf`` beside the book: title,
  creators, identifiers, publisher, date, language and the calibre series fields.
* An audiobook's tags, through mutagen: MP4 atoms for m4b and m4a, ID3 for mp3 (the album is usually the book).
* The names of the file and its folder, which is the weakest evidence there is.

Everything is returned as plain values in ``Evidence``; reading a file that cannot be read gives empty evidence, and the
caller decides what that means. File contents are never modified.
"""
from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from ..library import identifiers
from ..refusal import Refusal
from .models import FileRole, ItemFile

#: Package documents are small; anything bigger is not read (it is not a book's metadata).
MAX_XML_BYTES = 5 * 1024 * 1024
_NS = {"dc": "http://purl.org/dc/elements/1.1/", "opf": "http://www.idpf.org/2007/opf",
       "c": "urn:oasis:names:tc:opendocument:xmlns:container"}
_ISBN_IN_TEXT = re.compile(r"(?:97[89][\s-]?)?(?:\d[\s-]?){9}[\dXx]")


@dataclass(slots=True)
class Evidence:
    """The claims a copy's files make. Empty fields are claims not made."""

    source: str = "name"  # epub, opf, mp4, id3 or name: where the strongest claims came from
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    narrators: list[str] = field(default_factory=list)
    isbns: list[str] = field(default_factory=list)  # ISBN-13, normalised
    asins: list[str] = field(default_factory=list)
    series: str | None = None
    series_index: float | None = None
    publisher: str | None = None
    year: int | None = None
    language: str | None = None
    duration_seconds: int | None = None
    #: The name of the file or folder, as a last resort for a title.
    name_title: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Evidence":
        known = {name for name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in known})

    @property
    def embedded(self) -> bool:
        """A title and authors that came from inside the files, not from their names."""
        return self.source != "name" and bool(self.title) and bool(self.authors)


def _text(value: Any) -> str | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    text = " ".join(str(value).split()) if value is not None else ""
    return text or None


def _isbn(value: str | None) -> str | None:
    if not value:
        return None
    for match in _ISBN_IN_TEXT.finditer(value):
        try:
            return identifiers.normalise("isbn", match.group(0))[1]
        except Refusal:
            continue
    return None


def _asin(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return identifiers.normalise("asin", value)[1]
    except Refusal:
        return None


def _year(value: str | None) -> int | None:
    match = re.match(r"\s*(\d{4})", value or "")
    return int(match.group(1)) if match else None


def _add(found: list[str], value: str | None) -> None:
    if value and value not in found:
        found.append(value)


# --- OPF (inside an EPUB, or loose beside a book) ------------------------------------------------------------------


def parse_opf(data: bytes) -> Evidence:
    """The claims in a package document. Not well-formed or too big is empty evidence."""
    evidence = Evidence(source="opf")
    if len(data) > MAX_XML_BYTES:
        return evidence
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return evidence
    metadata = root.find("opf:metadata", _NS)
    if metadata is None:
        metadata = root.find("{*}metadata")
    if metadata is None:
        return evidence
    evidence.title = _text(getattr(metadata.find("dc:title", _NS), "text", None))
    for creator in metadata.findall("dc:creator", _NS):
        role = creator.get("{http://www.idpf.org/2007/opf}role")
        name = _text(creator.text)
        if name and role in (None, "aut"):
            _add(evidence.authors, name)
        elif name and role == "nrt":
            _add(evidence.narrators, name)
    for identifier in metadata.findall("dc:identifier", _NS):
        text = _text(identifier.text) or ""
        scheme = (identifier.get("{http://www.idpf.org/2007/opf}scheme") or "").lower()
        if scheme == "asin" or text.lower().startswith("urn:asin:"):
            _add(evidence.asins, _asin(text.split(":")[-1]))
        elif scheme == "isbn" or text.lower().startswith("urn:isbn:") or _isbn(text):
            _add(evidence.isbns, _isbn(text))
    evidence.publisher = _text(getattr(metadata.find("dc:publisher", _NS), "text", None))
    evidence.language = _text(getattr(metadata.find("dc:language", _NS), "text", None))
    evidence.year = _year(_text(getattr(metadata.find("dc:date", _NS), "text", None)))
    for meta in metadata.findall("opf:meta", _NS) + metadata.findall("{*}meta"):
        name, content = meta.get("name"), meta.get("content")
        if name == "calibre:series" and content:
            evidence.series = _text(content)
        elif name == "calibre:series_index" and content:
            try:
                evidence.series_index = float(content)
            except ValueError:
                pass
    return evidence


def read_epub(path: Path) -> Evidence:
    try:
        with zipfile.ZipFile(path) as book:
            container = book.read("META-INF/container.xml")
            if len(container) > MAX_XML_BYTES:
                return Evidence(source="epub")
            rootfile = ElementTree.fromstring(container).find(".//c:rootfile", _NS)
            full_path = rootfile.get("full-path") if rootfile is not None else None
            if not full_path or book.getinfo(full_path).file_size > MAX_XML_BYTES:
                return Evidence(source="epub")
            evidence = parse_opf(book.read(full_path))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, ValueError):
        return Evidence(source="epub")
    evidence.source = "epub"
    return evidence


# --- audio tags ---------------------------------------------------------------------------------------------------


def from_mp4_tags(tags: dict[str, Any], length: float | None) -> Evidence:
    """Map MP4 atoms to evidence. Audiobooks put the book's title in the name or album atom and the author in the
    artist atom; the narrator goes in ``©nrt`` or, by some tools, the composer."""
    evidence = Evidence(source="mp4")
    evidence.title = _text(tags.get("\xa9nam")) or _text(tags.get("\xa9alb"))
    for name in _split_people(tags.get("aART") or tags.get("\xa9ART")):
        _add(evidence.authors, name)
    for name in _split_people(tags.get("\xa9nrt") or tags.get("\xa9wrt")):
        _add(evidence.narrators, name)
    evidence.year = _year(_text(tags.get("\xa9day")))
    for key, value in tags.items():
        if isinstance(key, str) and key.startswith("----:") and key.lower().endswith(":asin"):
            raw = value[0] if isinstance(value, list) and value else value
            _add(evidence.asins, _asin(raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else _text(raw)))
    evidence.duration_seconds = int(length) if length else None
    return evidence


def from_id3_tags(frames: dict[str, Any], length: float | None) -> Evidence:
    """Map ID3 frames to evidence. On an audiobook split over many files the album is the book, the track title is
    the chapter, so the album wins when there is one."""
    evidence = Evidence(source="id3")
    evidence.title = _text(frames.get("TALB")) or _text(frames.get("TIT2"))
    for name in _split_people(frames.get("TPE1")):
        _add(evidence.authors, name)
    for name in _split_people(frames.get("TPE2") or frames.get("TCOM")):
        _add(evidence.narrators, name)
    evidence.year = _year(_text(frames.get("TDRC")))
    evidence.duration_seconds = int(length) if length else None
    return evidence


def _split_people(value: Any) -> list[str]:
    parts = value if isinstance(value, (list, tuple)) else [value]
    names: list[str] = []
    for part in parts:
        for piece in re.split(r"[;/]", _text(part) or ""):
            name = " ".join(piece.split())
            if name:
                names.append(name)
    return names


def read_audio(path: Path) -> Evidence:
    """Tags and length of one audio file. mutagen raises on anything it cannot parse; that is empty evidence."""
    import mutagen
    from mutagen.id3 import ID3

    extension = path.suffix.lower().lstrip(".")
    try:
        if extension in ("m4b", "m4a", "mp4"):
            audio = mutagen.File(path)
            if audio is None or audio.tags is None:
                return Evidence(source="mp4")
            return from_mp4_tags(dict(audio.tags), getattr(audio.info, "length", None))
        frames = {key.split(":")[0]: [str(text) for text in value.text] for key, value in ID3(path).items()
                  if hasattr(value, "text")}
    except Exception:  # noqa: BLE001 - mutagen has no common base; an unreadable file is evidence of nothing
        return Evidence(source="id3" if extension == "mp3" else "mp4")
    length = None
    try:
        info = mutagen.File(path)
        length = getattr(getattr(info, "info", None), "length", None)
    except Exception:  # noqa: BLE001
        pass
    return from_id3_tags(frames, length)


# --- a whole item ------------------------------------------------------------------------------------------------


def read_item(origin: Path, label: str, files: list[ItemFile], *, keep_identifier_only: bool = False) -> Evidence:
    """The evidence of one item: its first readable part, any loose OPF beside it, and its name as a last resort.

    For an audiobook of many files the first part speaks for the book and the lengths of all parts are added up.
    """
    parts = [file for file in files if file.role == FileRole.PART.value]
    evidence = Evidence(source="name")
    first = None
    for file in parts:
        path = origin / file.path
        extension = posixpath.splitext(file.path)[1].lstrip(".").lower()
        found = read_epub(path) if extension == "epub" else read_audio(path) if extension in (
            "m4b", "m4a", "mp3") else Evidence(source="name")
        if first is None and (found.title or found.authors):
            first = found
        elif keep_identifier_only and evidence.source == "name" and (found.isbns or found.asins):
            # A single-book grab can check an identifier against its target even when no part names the book.
            evidence = found
    if first is not None:
        evidence = first
    total = 0
    for file in parts:
        if posixpath.splitext(file.path)[1].lower() in (".mp3", ".m4b", ".m4a"):
            part = read_audio(origin / file.path)
            total += part.duration_seconds or 0
    if total:
        evidence.duration_seconds = total
    for file in files:
        if file.role == FileRole.EVIDENCE.value and file.path.lower().endswith(".opf"):
            try:
                loose = parse_opf((origin / file.path).read_bytes()[: MAX_XML_BYTES + 1])
            except OSError:
                continue
            for name in ("title", "series", "series_index", "publisher", "year", "language"):
                if getattr(evidence, name) in (None, "") and getattr(loose, name):
                    setattr(evidence, name, getattr(loose, name))
            for name in ("authors", "narrators", "isbns", "asins"):
                for value in getattr(loose, name):
                    _add(getattr(evidence, name), value)
            if evidence.source == "name" and (loose.title or loose.authors):
                evidence.source = "opf"
    evidence.name_title = " ".join(label.replace("_", " ").split()) or None
    return evidence


__all__ = ["Evidence", "MAX_XML_BYTES", "from_id3_tags", "from_mp4_tags", "parse_opf", "read_audio", "read_epub",
           "read_item"]
