"""PROTOTYPE (#60): scan a source and build the adoption plan. Throwaway: wipe me.

Read-only: nothing is moved, copied, written or modified in the source. The scan does the work a real preview
has to do before it can show a single row: read Calibre's metadata.db (evidence, ADR 0002), list every book
folder, compare database to disk, walk the plain folders, decide each file's destination, and find the rows
that need a warning.

Vocabulary follows CONTEXT.md: *adoption*, *leftover*, *media*, *copy*, *source*. Layout of the destination
(``{root}/{Author}/{Title}/...``) is an invented stand-in; the real layout is another ticket.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# Where each group of sources would be and land. Display strings only; the scan reads the real directory.
TOPS = {
    "calibre-books":  dict(label="Calibre library: books",      src="/srv/calibre",          root="/library/books",      kind="book"),
    "calibre-audio":  dict(label="Calibre library: audio formats", src="/srv/calibre",        root="/library/audiobooks", kind="audiobook"),
    "folders-books":  dict(label="Plain folders: ebooks",       src="/srv/old/ebooks",       root="/library/books",      kind="book"),
    "folders-audio":  dict(label="Plain folders: audiobooks",   src="/srv/old/audiobooks",   root="/library/audiobooks", kind="audiobook"),
}
EBOOK = {".epub", ".azw3", ".mobi", ".pdf"}
AUDIO = {".mp3", ".m4b", ".m4a", ".flac"}

# Closed list, like Reasons in #59. 'warn' needs a look; 'info' is only said.
WARNINGS = {
    "same_format_twice": ("warn", "A second copy in the same format would land beside the first. Copy naming for that case is not decided."),
    "missing_file":      ("warn", "Calibre's database lists a format that is not on disk. It cannot be moved."),
    "long_path":         ("warn", "A destination name is over 200 bytes. It may not fit on every filesystem, so it would be shortened."),
    "near_match":        ("info", "Looks like a book already coming in from Calibre. A near match is never merged automatically: it goes to review."),
    "joins_existing":    ("info", "Same title and authors (or a shared ISBN) as another Calibre book, so it becomes another copy of one media."),
    "no_id":             ("info", "A plain folder has no curated record. It goes through identification and may land in review."),
    "sanitised":         ("info", "Characters not allowed on some filesystems are replaced in the new name."),
}
WARN_ORDER = list(WARNINGS)


def san(s: str) -> str:
    return "".join("_" if c in '<>:"/\\|?*' else c for c in s).strip(". ")


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)|^the ", "", s.lower()))


@dataclass(slots=True)
class Item:
    """One media's files in one source folder: a Calibre book (per kind), a plain ebook, an audiobook folder."""
    id: int
    top: str
    author: str
    title: str
    src: str                 # folder relative to the source root ('' for a loose file's author folder)
    dst: str                 # folder relative to the destination root
    ident: str | None
    files: list = field(default_factory=list)    # (op, src_name, dst_rel_path, size); op is move|leftover|write|missing
    warns: set = field(default_factory=set)

    @property
    def akey(self) -> str:
        return f"{self.top}/{self.author}"


class Plan:
    def __init__(self):
        self.items: list[Item] = []
        self.timings: dict[str, float] = {}
        self.counts: dict[str, int] = {}
        self.tops: dict[str, list[Item]] = {}
        self.authors: dict[str, list[Item]] = {}      # akey -> items (insertion order is source order)
        self.moves: dict[str, int] = {}               # top -> files to move, whatever the selection
        self.rev = 0                                  # bumps on every change to the selection
        self.excluded: set = set()                    # top keys, author keys, and item ids that are left out

    # ---- selection: an item is in unless it, its author group, or its top group is excluded
    def selected(self, it: Item) -> bool:
        ex = self.excluded
        return it.id not in ex and it.akey not in ex and it.top not in ex

    def group_state(self, key) -> tuple[int, int]:
        """(selected items, items) for a top key or an author key."""
        its = self.tops.get(key) or self.authors.get(key) or []
        return sum(self.selected(i) for i in its), len(its)

    def tally(self, only_selected=True) -> dict:
        t = dict(media=0, move=0, leftover=0, write=0, missing=0, bytes=0, review=0, warn_items=0,
                 by_warn={c: [0, 0] for c in WARN_ORDER})      # code -> [items, files moved]
        for it in self.items:
            if only_selected and not self.selected(it):
                continue
            t["media"] += 1
            nmove = 0
            for op, _s, _d, size in it.files:
                t[op] += 1
                if op == "move":
                    nmove += 1
                    t["bytes"] += size
            if it.warns & {"no_id", "near_match"}:
                t["review"] += 1
            if any(WARNINGS[w][0] == "warn" for w in it.warns):
                t["warn_items"] += 1
            for w in it.warns:
                t["by_warn"][w][0] += 1
                t["by_warn"][w][1] += nmove
        return t


def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def build(source: str | Path, progress=None) -> Plan:
    """Scan ``source`` (the layout written by sample.py) into a Plan, timing each phase."""
    source = Path(source)
    plan = Plan()
    tm = plan.timings
    prog = progress or (lambda *a: None)
    nid = 0
    total_start = time.perf_counter()

    def new(top, author, title, src, ident):
        nonlocal nid
        nid += 1
        it = Item(nid, top, author, title, src, f"{san(author)}/{san(title)}", ident)
        plan.items.append(it)
        return it

    # ---- 1. Calibre: metadata.db plus a listing of every book folder
    t = time.perf_counter()
    cal = source / "calibre"
    db = sqlite3.connect(f"file:{cal / 'metadata.db'}?mode=ro", uri=True)       # evidence only, never modified
    fmts = defaultdict(list)
    for book, fmt, size, name in db.execute("SELECT book, format, uncompressed_size, name FROM data ORDER BY id"):
        fmts[book].append((fmt.lower(), size, name))
    books = db.execute("SELECT b.id, b.title, b.author_sort, b.path, (SELECT val FROM identifiers i WHERE i.book=b.id AND i.type='isbn') "
                       "FROM books b ORDER BY b.path").fetchall()
    db.close()
    tm["calibre_db"] = time.perf_counter() - t

    t = time.perf_counter()
    for n, (bid, title, author, path, isbn) in enumerate(books):
        on_disk = {e.name: e for e in os.scandir(cal / path)}
        listed = set()
        by_kind: dict[str, Item] = {}
        for ext, size, name in fmts[bid]:
            fname = f"{name}.{ext}"
            listed.add(fname)
            kind_top = "calibre-audio" if f".{ext}" in AUDIO else "calibre-books"
            it = by_kind.get(kind_top) or by_kind.setdefault(kind_top, new(kind_top, author, title, path, isbn))
            dst = f"{it.dst}/{san(title)}.{ext}"
            if fname in on_disk:
                it.files.append(("move", fname, dst, size))
            else:
                it.files.append(("missing", fname, dst, size))
                it.warns.add("missing_file")
        main = by_kind.get("calibre-books") or next(iter(by_kind.values()), None)
        for fname, e in on_disk.items():
            if fname in listed or main is None:
                continue
            main.files.append(("leftover", fname, f".libraryassembler/leftovers/{main.dst}/{fname}", e.stat().st_size))
        for it in by_kind.values():
            it.files.append(("write", "", f"{it.dst}/metadata.opf", 1024))   # the library writes its own opf (ADR 0002)
        if n % 500 == 0:
            prog("Reading the Calibre library", n, len(books))
    tm["calibre_walk"] = time.perf_counter() - t

    # ---- 2. plain folders
    t = time.perf_counter()
    eb = source / "ebooks"
    authors = sorted(os.scandir(eb), key=lambda e: e.name)
    for n, a in enumerate(authors):
        loose = None
        for e in sorted(os.scandir(a.path), key=lambda e: e.name):
            if Path(e.name).suffix.lower() in EBOOK:
                title = Path(e.name).stem
                it = new("folders-books", a.name, title, a.name, None)
                it.files.append(("move", e.name, f"{it.dst}/{san(title)}{Path(e.name).suffix.lower()}", e.stat().st_size))
                it.files.append(("write", "", f"{it.dst}/metadata.opf", 1024))
                it.warns.add("no_id")
            else:                                           # a stray file in the author folder, belonging to no book
                loose = loose or new("folders-books", a.name, "(loose files)", a.name, None)
                loose.files.append(("leftover", e.name, f".libraryassembler/leftovers/{san(a.name)}/{e.name}", e.stat().st_size))
        if n % 200 == 0:
            prog("Reading the ebook folders", n, len(authors))
    ab = source / "audiobooks"
    authors = sorted(os.scandir(ab), key=lambda e: e.name)
    for n, a in enumerate(authors):
        for d in sorted(os.scandir(a.path), key=lambda e: e.name):
            it = new("folders-audio", a.name, d.name, f"{a.name}/{d.name}", None)
            for e in sorted(os.scandir(d.path), key=lambda e: e.name):
                if Path(e.name).suffix.lower() in AUDIO:
                    it.files.append(("move", e.name, f"{it.dst}/{e.name}", e.stat().st_size))
                else:
                    it.files.append(("leftover", e.name, f".libraryassembler/leftovers/{it.dst}/{e.name}", e.stat().st_size))
            it.files.append(("write", "", f"{it.dst}/metadata.opf", 1024))
            it.warns.add("no_id")
        if n % 100 == 0:
            prog("Reading the audiobook folders", n, len(authors))
    tm["folders_walk"] = time.perf_counter() - t

    # ---- 3. decide: warnings, joins, near matches
    t = time.perf_counter()
    prog("Checking names and duplicates", 0, 1)
    seen: dict[tuple, Item] = {}                 # (kind, author, title) -> first Calibre item
    formats: dict[tuple, set] = defaultdict(set)
    by_isbn: dict[str, tuple] = {}
    for it in plan.items:
        kind = TOPS[it.top]["kind"]
        if it.top.startswith("calibre"):
            key = by_isbn.get(it.ident) if it.ident and it.ident in by_isbn else (kind, norm(it.author), norm(it.title))
            if it.ident:
                by_isbn.setdefault(it.ident, key)
            if key in seen:
                it.warns.add("joins_existing")
            seen.setdefault(key, it)
            for op, _s, dst, _z in it.files:
                if op in ("move", "missing"):
                    ext = dst.rsplit(".", 1)[-1]
                    if ext in formats[key]:
                        it.warns.add("same_format_twice")
                    formats[key].add(ext)
        elif (kind, norm(it.author), norm(it.title)) in seen:
            it.warns.add("near_match")
        if san(it.title) != it.title or san(it.author) != it.author:
            it.warns.add("sanitised")
        if any(len(part.encode()) > 200 for _o, _s, dst, _z in it.files for part in dst.split("/")):
            it.warns.add("long_path")
    tm["decide"] = time.perf_counter() - t

    # ---- 4. group
    t = time.perf_counter()
    for it in plan.items:
        plan.tops.setdefault(it.top, []).append(it)
        plan.authors.setdefault(it.akey, []).append(it)
        plan.moves[it.top] = plan.moves.get(it.top, 0) + sum(f[0] == 'move' for f in it.files)
    plan.counts = dict(files=sum(len(i.files) for i in plan.items), media=len(plan.items), authors=len(plan.authors))
    tm["group"] = time.perf_counter() - t
    tm["total"] = time.perf_counter() - total_start
    return plan
