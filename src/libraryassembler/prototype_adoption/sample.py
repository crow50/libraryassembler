"""PROTOTYPE (#60): generate a synthetic existing library on disk. Throwaway: wipe me.

Writes a real tree so the scan has real filesystem and SQLite work to do:

    <dir>/calibre/metadata.db                 Calibre schema, trimmed to the tables adoption reads
    <dir>/calibre/<Author>/<Title> (<id>)/    <Title> - <Author>.epub|azw3|pdf|m4b, cover.jpg, metadata.opf
    <dir>/ebooks/<Author>/<Title>.epub        a plain folder of ebooks (no curated record), plus strays
    <dir>/audiobooks/<Author>/<Title>/NN - <Title>.mp3   plain audiobook folders, many parts each

Files are sparse (apparent size only), so a library of 100k files costs inodes, not disk.
Names are invented; the seeded oddities are the ones a real library has (see WARNINGS in scan.py).
"""
from __future__ import annotations

import os
import random
import sqlite3
import time
from pathlib import Path

FIRST = ("Ada Brandon Carmen Dmitri Elena Frank Greta Hiro Ines Jonas Katya Liam Mira Nolan Olga Pedro Quinn "
         "Rosa Soren Tessa Umar Vera Wen Xavier Yara Zane Amara Bruno Chloe Dev Esme Farid Gwen Hugo Isla Jules "
         "Kofi Lena Marco Nadia Omar Priya Rafael Sunita Tomas Una Viktor Wanda Yusuf Zoe").split()
LAST = ("Abara Bellamy Castell Dunmore Eriksen Faulkner Grimaldi Hartwell Ibarra Jankowski Kovacs Lindqvist "
        "Moreau Nakamura Okafor Pemberton Quillfeather Rasmussen Sandoval Thorne Underhill Vasquez Whitlock "
        "Xiong Yamada Zielinski Ashworth Blackwood Calloway Delacroix Ellery Fairbanks Galloway Hawthorne "
        "Iverson Jessop Kingsley Lockhart Merriweather Northcott Oyelaran Prescott Radcliffe Stanhope Tavares "
        "Ulloa Vandermeer Winterbourne Yardley Zeller").split()
ADJ = ("Silent Broken Last Hidden Burning Frozen Golden Hollow Iron Lost Midnight Narrow Pale Quiet Rising "
       "Scarlet Shattered Slow Tangled Unseen Wandering Winter Crooked Distant Electric Gilded Humble Jagged").split()
NOUN = ("Harbor Orchard Cartographer Empire Garden Lantern Archive Compass Tide Bridge Meridian Citadel Almanac "
        "Reckoning Sparrow Foundry Labyrinth Lighthouse Monsoon Observatory Pilgrim Quarry Relic Signal Tributary "
        "Vessel Wilderness Atlas Beacon Cipher Dynasty Engine Fable Glacier Horizon").split()
SUBTITLE = ("A Novel", "The Complete Edition", "Book One", "A Memoir", "Revised and Expanded", "Tales of the Coast")
STRAY = ("Thumbs.db", ".DS_Store", "info.nfo", "playlist.m3u")


def _title(rng: random.Random) -> str:
    r = rng.random()
    if r < 0.4:
        t = f"The {rng.choice(ADJ)} {rng.choice(NOUN)}"
    elif r < 0.7:
        t = f"{rng.choice(NOUN)} of the {rng.choice(NOUN)}"
    else:
        t = f"{rng.choice(ADJ)} {rng.choice(NOUN)}s"
    if rng.random() < 0.10:
        t += f": {rng.choice(SUBTITLE)}"          # a colon: illegal in some filesystems, sanitised on the way in
    elif rng.random() < 0.01:
        t += f" ({rng.choice(NOUN)}?)"
    return t


def _san(s: str) -> str:
    return "".join("_" if c in '<>:"/\\|?*' else c for c in s).strip(". ")


def _touch(path: Path, size: int) -> None:
    with open(path, "wb") as f:
        f.truncate(size)


def _opf(title: str, author: str, ident: str | None) -> str:
    i = f'<dc:identifier opf:scheme="ISBN">{ident}</dc:identifier>' if ident else ""
    return (f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title><dc:creator>{author}</dc:creator>{i}</metadata></package>")


def generate(dest: str | Path, books: int = 3000, seed: int = 60, log=print) -> dict:
    """Create the library under ``dest`` (must not exist). Returns counts. ``books`` is the Calibre book count;
    plain ebooks are books/5 and plain audiobooks books/7.5, giving about 5.3 files per Calibre book overall."""
    rng = random.Random(seed)
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(dest)
    t0 = time.perf_counter()
    cal = dest / "calibre"
    cal.mkdir(parents=True)
    n_files = 0
    authors = [f"{rng.choice(FIRST)} {rng.choice(LAST)}" for _ in range(max(10, books // 4))]
    authors = sorted(set(authors))

    db = sqlite3.connect(cal / "metadata.db")
    db.executescript("""
      CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, author_sort TEXT, path TEXT, has_cover BOOL, pubdate TEXT);
      CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
      CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INT, author INT);
      CREATE TABLE data (id INTEGER PRIMARY KEY, book INT, format TEXT, uncompressed_size INT, name TEXT);
      CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INT, type TEXT, val TEXT);
      CREATE INDEX identifiers_idx ON identifiers (book);   -- Calibre's own schema has these indexes
      CREATE INDEX data_idx ON data (book);
    """)
    aid = {a: i + 1 for i, a in enumerate(authors)}
    db.executemany("INSERT INTO authors VALUES (?,?)", [(i, a) for a, i in aid.items()])

    made: list[tuple[str, str, str | None]] = []       # (author, title, isbn) for planting duplicates
    data_id = ident_id = 0
    for bid in range(1, books + 1):
        if made and rng.random() < 0.015:                          # a duplicate of an earlier book
            author, title, isbn = rng.choice(made)
            if rng.random() < 0.5:
                isbn = None                                         # half share an identifier, half match by name only
        else:
            author, title = rng.choice(authors), _title(rng)
            if rng.random() < 0.003:
                title += " " + " ".join(rng.choice(NOUN) for _ in range(30))    # a pathologically long title
            isbn = f"978{rng.randrange(10**9, 10**10)}" if rng.random() < 0.8 else None
            made.append((author, title, isbn))
        folder = f"{_san(title)[:35]} ({bid})"
        path = f"{_san(author)}/{folder}"
        (cal / path).mkdir(parents=True, exist_ok=True)
        db.execute("INSERT INTO books VALUES (?,?,?,?,?,?)", (bid, title, author, path, 1, f"{rng.randrange(1960, 2025)}-01-01"))
        db.execute("INSERT INTO books_authors_link (book, author) VALUES (?,?)", (bid, aid[author]))
        if isbn:
            ident_id += 1
            db.execute("INSERT INTO identifiers VALUES (?,?,?,?)", (ident_id, bid, "isbn", isbn))
        fmts = ["EPUB"] + (["AZW3"] if rng.random() < 0.2 else []) + (["PDF"] if rng.random() < 0.1 else [])
        if rng.random() < 0.02:
            fmts.append("M4B")                                      # an audio format on a Calibre book: its own audiobook media
        name = f"{_san(title)[:30]} - {_san(author)}"
        for f in fmts:
            size = rng.randrange(300_000, 3_000_000) if f != "M4B" else rng.randrange(150_000_000, 400_000_000)
            data_id += 1
            db.execute("INSERT INTO data VALUES (?,?,?,?,?)", (data_id, bid, f, size, name))
            if rng.random() < 0.005 and f != "EPUB":
                continue                                            # listed in the database, absent on disk
            _touch(cal / path / f"{name}.{f.lower()}", size)
            n_files += 1
        _touch(cal / path / "cover.jpg", 40_000)
        (cal / path / "metadata.opf").write_text(_opf(title, author, isbn))
        n_files += 2
        if bid % 1000 == 0:
            log(f"  calibre {bid}/{books}")
    db.commit()
    db.close()

    eb = dest / "ebooks"
    n_eb = books // 5
    for _ in range(n_eb):
        author, title = rng.choice(authors), _title(rng)
        if made and rng.random() < 0.03:
            author, title, _ = rng.choice(made)                     # also present in the Calibre library: a near match
        d = eb / _san(author)
        d.mkdir(parents=True, exist_ok=True)
        _touch(d / f"{_san(title)}.epub", rng.randrange(300_000, 3_000_000))
        n_files += 1
        if rng.random() < 0.15:
            _touch(d / rng.choice(STRAY), 100)
            n_files += 1

    ab = dest / "audiobooks"
    n_ab = int(books / 7.5)
    for _ in range(n_ab):
        author, title = rng.choice(authors), _title(rng)
        d = ab / _san(author) / _san(title)
        d.mkdir(parents=True, exist_ok=True)
        parts = rng.choice([1, 6, 10, 12, 14, 20, 30])
        for p in range(1, parts + 1):
            _touch(d / f"{p:02d} - {_san(title)}.mp3", rng.randrange(20_000_000, 90_000_000))
        _touch(d / "cover.jpg", 60_000)
        n_files += parts + 1
        if rng.random() < 0.3:
            _touch(d / rng.choice(STRAY), 100)
            n_files += 1
    log(f"generated {n_files} files in {time.perf_counter() - t0:.1f}s at {dest}")
    return dict(files=n_files, calibre_books=books, ebooks=n_eb, audiobooks=n_ab)
