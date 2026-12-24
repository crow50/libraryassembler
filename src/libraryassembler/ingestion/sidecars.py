"""The two files written beside a copy (spec 4.9, #146): ``metadata.opf`` and ``cover.jpg``.

The package document carries what the library knows (title, authors, narrator, identifiers, series as
``calibre:series`` and ``calibre:series_index``) so another tool reading the folder sees the same. The cover is the
book's own: a cover image that arrived with it, or the one an EPUB declares. Nothing inside a book or audio file is ever
modified.
"""
from __future__ import annotations

import posixpath
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from ..library.models import Copy, Media
from .evidence import MAX_XML_BYTES, Evidence

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
#: A cover bigger than this is not copied out of a book.
MAX_COVER_BYTES = 10 * 1024 * 1024
_IMAGE_TYPES = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png"}


def opf_bytes(media: Media, copy: Copy, evidence: Evidence, series: tuple[str, float | None] | None) -> bytes:
    """A package document for the copy, from what the library holds (not from the file's own claims, which may differ
    from a member's edits)."""
    ElementTree.register_namespace("dc", DC_NS)
    ElementTree.register_namespace("opf", OPF_NS)
    package = ElementTree.Element(f"{{{OPF_NS}}}package", {"version": "2.0", "unique-identifier": "library-id"})
    metadata = ElementTree.SubElement(package, f"{{{OPF_NS}}}metadata")

    def add(tag: str, text: str, **attributes: str) -> None:
        element = ElementTree.SubElement(metadata, f"{{{DC_NS}}}{tag}", attributes)
        element.text = text

    add("title", media.title)
    for author in media.author_names:
        add("creator", author, **{f"{{{OPF_NS}}}role": "aut"})
    for narrator in evidence.narrators:
        add("creator", narrator, **{f"{{{OPF_NS}}}role": "nrt"})
    add("identifier", f"libraryassembler:media:{media.id}", id="library-id")
    for identifier in media.identifiers:
        if identifier.scheme in ("isbn", "asin"):
            add("identifier", identifier.value, **{f"{{{OPF_NS}}}scheme": identifier.scheme.upper()})
    if media.description:
        add("description", media.description)
    if copy.publisher:
        add("publisher", copy.publisher)
    if copy.year:
        add("date", str(copy.year))
    if evidence.language:
        add("language", evidence.language)
    if series:
        ElementTree.SubElement(metadata, f"{{{OPF_NS}}}meta", {"name": "calibre:series", "content": series[0]})
        if series[1] is not None:
            ElementTree.SubElement(metadata, f"{{{OPF_NS}}}meta",
                                   {"name": "calibre:series_index", "content": f"{series[1]:g}"})
    ElementTree.indent(package)
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ElementTree.tostring(package, encoding="utf-8")


def cover_from_epub(path: Path) -> tuple[bytes, str] | None:
    """The cover an EPUB declares, as ``(bytes, "jpg" | "png")``, or ``None``."""
    try:
        with zipfile.ZipFile(path) as book:
            container = ElementTree.fromstring(book.read("META-INF/container.xml"))
            rootfile = container.find(f".//{{{CONTAINER_NS}}}rootfile")
            opf_path = rootfile.get("full-path") if rootfile is not None else None
            if not opf_path or book.getinfo(opf_path).file_size > MAX_XML_BYTES:
                return None
            package = ElementTree.fromstring(book.read(opf_path))
            manifest = {item.get("id"): item for item in package.iter(f"{{{OPF_NS}}}item")}
            cover_id = next((meta.get("content") for meta in package.iter(f"{{{OPF_NS}}}meta")
                             if meta.get("name") == "cover"), None)
            item = manifest.get(cover_id)  # an element with no children is falsy, so no "or" here
            if item is None:
                item = next((entry for entry in manifest.values()
                             if "cover-image" in (entry.get("properties") or "")), None)
            if item is None or item.get("media-type") not in _IMAGE_TYPES or not item.get("href"):
                return None
            href = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), item.get("href")))
            if href.startswith("..") or book.getinfo(href).file_size > MAX_COVER_BYTES:
                return None
            return book.read(href), _IMAGE_TYPES[item.get("media-type")]
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, ValueError):
        return None


__all__ = ["MAX_COVER_BYTES", "cover_from_epub", "opf_bytes"]
