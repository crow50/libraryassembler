# flake8: noqa: E501  (sample data: long literal rows are easier to read unwrapped)
"""PROTOTYPE sample data for the review queue (#59). Throwaway: wipe me.

Everything here is invented sample data. Works are real titles so the evidence
reads naturally, but identifiers are generated and no provider is ever called.

Vocabulary follows CONTEXT.md: an *arrival* is the job, each *copy* inside it is
an item, a copy in *review* stays in *staging*, a *reason* is one code from a
closed list. Providers are Hardcover, Open Library, Audnexus (ADR 0008).
"""
from __future__ import annotations

import zlib

# Closed list of reasons an item is in review (CONTEXT.md: Reason).
REASONS = {
    "no_identifier": "No ISBN or ASIN in the file, so title and author alone are not enough to go on without you.",
    "no_embedded": "The file carries no embedded metadata; only its name could be parsed.",
    "author_disagree": "The embedded author and the folder name name different people.",
    "identifier_disagrees": "The embedded identifier resolves to a different title than the embedded title says.",
    "candidates_tied": "Two candidates are almost equally likely.",
    "low_confidence": "The best candidate is below the confidence needed to proceed on its own.",
    "no_candidate": "No metadata provider returned a candidate.",
    "near_match_held": "Looks like a media the library already holds. A near match is never merged automatically.",
    "parts_disagree": "The parts of this copy carry different embedded tags.",
}

# ---------------------------------------------------------------- catalogue
# What the fake providers know. Also the haystack for "search and pick".
CAT: dict[str, dict] = {}


def _isbn(key: str) -> str:
    return "978" + f"{zlib.crc32(key.encode()):010d}"[-10:]


def _asin(key: str) -> str:
    return "B0" + f"{zlib.crc32(key.encode()):08X}"


def work(key, kind, title, authors, series=None, pos=None, year=None,
         narrator=None, duration=None, providers=None):
    default = ["Hardcover", "Open Library"] if kind == "book" else ["Audnexus"]
    CAT[key] = dict(
        key=key, kind=kind, title=title, authors=authors, series=series, pos=pos,
        year=year, narrator=narrator, duration=duration,
        ident=_isbn(key) if kind == "book" else _asin(key),
        providers=providers or default,
    )


# books
work("b_dune", "book", "Dune", "Frank Herbert", "Dune", 1, 1965)
work("b_dune_messiah", "book", "Dune Messiah", "Frank Herbert", "Dune", 2, 1969)
work("b_phm", "book", "Project Hail Mary", "Andy Weir", None, None, 2021, providers=["Hardcover", "Open Library", "Google Books"])
work("b_martian", "book", "The Martian", "Andy Weir", None, None, 2014)
work("b_lw", "book", "Leviathan Wakes", "James S. A. Corey", "The Expanse", 1, 2011)
work("b_cw", "book", "Caliban's War", "James S. A. Corey", "The Expanse", 2, 2012)
work("b_ag", "book", "Abaddon's Gate", "James S. A. Corey", "The Expanse", 3, 2013)
work("b_mistborn", "book", "Mistborn: The Final Empire", "Brandon Sanderson", "Mistborn", 1, 2006)
work("b_wok", "book", "The Way of Kings", "Brandon Sanderson", "The Stormlight Archive", 1, 2010)
work("b_wor", "book", "Words of Radiance", "Brandon Sanderson", "The Stormlight Archive", 2, 2014)
work("b_hobbit", "book", "The Hobbit", "J. R. R. Tolkien", None, None, 1937)
work("b_notw", "book", "The Name of the Wind", "Patrick Rothfuss", "The Kingkiller Chronicle", 1, 2007)
work("b_neuromancer", "book", "Neuromancer", "William Gibson", "Sprawl", 1, 1984)
work("b_snowcrash", "book", "Snow Crash", "Neal Stephenson", None, None, 1992)
work("b_hyperion", "book", "Hyperion", "Dan Simmons", "Hyperion Cantos", 1, 1989)
work("b_fall_hyperion", "book", "The Fall of Hyperion", "Dan Simmons", "Hyperion Cantos", 2, 1990)
work("b_lhod", "book", "The Left Hand of Darkness", "Ursula K. Le Guin", "Hainish Cycle", 4, 1969)
work("b_earthsea", "book", "A Wizard of Earthsea", "Ursula K. Le Guin", "Earthsea", 1, 1968)
work("b_earthsea_quartet", "book", "The Earthsea Quartet", "Ursula K. Le Guin", "Earthsea", None, 1993)
work("b_dispossessed", "book", "The Dispossessed", "Ursula K. Le Guin", "Hainish Cycle", 5, 1974)
work("b_circe", "book", "Circe", "Madeline Miller", None, None, 2018)
work("b_piranesi", "book", "Piranesi", "Susanna Clarke", None, None, 2020)
work("b_jsmn", "book", "Jonathan Strange & Mr Norrell", "Susanna Clarke", None, None, 2004)
work("b_station11", "book", "Station Eleven", "Emily St. John Mandel", None, None, 2014)
work("b_3body", "book", "The Three-Body Problem", "Cixin Liu", "Remembrance of Earth's Past", 1, 2008)
work("b_darkforest", "book", "The Dark Forest", "Cixin Liu", "Remembrance of Earth's Past", 2, 2008)
work("b_memory_empire", "book", "A Memory Called Empire", "Arkady Martine", "Teixcalaan", 1, 2019)
work("b_fire_deep", "book", "A Fire Upon the Deep", "Vernor Vinge", "Zones of Thought", 1, 1992)
work("b_fifth_season", "book", "The Fifth Season", "N. K. Jemisin", "The Broken Earth", 1, 2015)
work("b_enders_game", "book", "Ender's Game", "Orson Scott Card", "Ender's Saga", 1, 1985)
work("b_enders_shadow", "book", "Ender's Shadow", "Orson Scott Card", "Ender's Shadow", 1, 1999)
work("b_gone_girl", "book", "Gone Girl", "Gillian Flynn", None, None, 2012)
work("b_annihilation", "book", "Annihilation", "Jeff VanderMeer", "Southern Reach", 1, 2014)
work("b_foundation", "book", "Foundation", "Isaac Asimov", "Foundation", 1, 1951)

# audiobooks (their own media, ADR 0001)
work("a_phm", "audiobook", "Project Hail Mary", "Andy Weir", None, None, 2021, "Ray Porter", "16:10")
work("a_martian", "audiobook", "The Martian", "Andy Weir", None, None, 2013, "R. C. Bray", "10:53")
work("a_lw", "audiobook", "Leviathan Wakes", "James S. A. Corey", "The Expanse", 1, 2011, "Jefferson Mays", "20:07")
work("a_dune_cast", "audiobook", "Dune", "Frank Herbert", "Dune", 1, 2007, "Scott Brick; Orlagh Cassidy; Euan Morton", "21:02")
work("a_dune_vance", "audiobook", "Dune", "Frank Herbert", "Dune", 1, 2020, "Simon Vance", "20:41")
work("a_hobbit_inglis", "audiobook", "The Hobbit", "J. R. R. Tolkien", None, None, 1990, "Rob Inglis", "11:08")
work("a_hobbit_serkis", "audiobook", "The Hobbit", "J. R. R. Tolkien", None, None, 2020, "Andy Serkis", "11:00")
work("a_notw", "audiobook", "The Name of the Wind", "Patrick Rothfuss", "The Kingkiller Chronicle", 1, 2009, "Nick Podehl", "27:55")
work("a_wok", "audiobook", "The Way of Kings", "Brandon Sanderson", "The Stormlight Archive", 1, 2010, "Michael Kramer; Kate Reading", "45:29")
work("a_circe", "audiobook", "Circe", "Madeline Miller", None, None, 2018, "Perdita Weeks", "19:55")
work("a_fifth_season", "audiobook", "The Fifth Season", "N. K. Jemisin", "The Broken Earth", 1, 2015, "Robin Miles", "15:49")
work("a_3body", "audiobook", "The Three-Body Problem", "Cixin Liu", "Remembrance of Earth's Past", 1, 2014, "Luke Daniels", "13:25")
work("a_piranesi", "audiobook", "Piranesi", "Susanna Clarke", None, None, 2020, "Chiwetel Ejiofor", "10:15")

# ------------------------------------------------------------------ arrivals
ARRIVALS: dict[str, dict] = {}
ITEMS: list[dict] = []


def arrival(key, source, label, note=""):
    ARRIVALS[key] = dict(key=key, source=source, label=label, note=note)


def add(arr, kind, files, emb, parsed, cands, reason, detail="", dur=None):
    """One copy waiting in review. cands: [(catalogue key, confidence)] best first."""
    ITEMS.append(dict(
        id=len(ITEMS) + 1, arrival=arr, kind=kind, files=files, emb=emb, parsed=parsed,
        cands=[dict(CAT[k], conf=c) for k, c in cands], reason=reason, detail=detail,
    ))


def single(source, filename, kind, emb, parsed, cands, reason, detail=""):
    key = f"s{len(ARRIVALS) + 1}"
    arrival(key, source, filename)
    add(key, kind, [filename], emb, parsed, cands, reason, detail)


# --- a series pack: one arrival, three copies
arrival("pack", "Upload", "James S. A. Corey - The Expanse 1-3.zip", "series pack, split into three copies")
EXPANSE_ABRAHAM = "Daniel Abraham; Ty Franck"
add("pack", "book", ["01 - Leviathan Wakes.epub"],
    dict(title="Leviathan Wakes", authors=EXPANSE_ABRAHAM, series="The Expanse", pos=1, year=2011),
    dict(title="Leviathan Wakes", authors="James S. A. Corey", series="The Expanse", pos=1),
    [("b_lw", .90)], "author_disagree", "Embedded author is the pair behind the pen name.")
add("pack", "book", ["02 - Caliban's War.epub"],
    dict(title="Caliban's War", authors=EXPANSE_ABRAHAM, series="The Expanse", pos=2, year=2012),
    dict(title="Caliban's War", authors="James S. A. Corey", series="The Expanse", pos=2),
    [("b_cw", .90)], "author_disagree", "Embedded author is the pair behind the pen name.")
add("pack", "book", ["03 - Abaddon's Gate.epub"],
    dict(title="Abaddon's Gate", authors=EXPANSE_ABRAHAM, series="The Expanse", pos=3, year=2013,
         ident=CAT["b_cw"]["ident"]),
    dict(title="Abaddon's Gate", authors="James S. A. Corey", series="The Expanse", pos=3),
    [("b_cw", .71), ("b_ag", .69)], "identifier_disagrees",
    "The embedded ISBN belongs to book 2 (a publisher tagging error).")

# --- an audiobook with several parts (an adopted folder)
arrival("notw", "Adoption", "old-audio/Patrick Rothfuss/The Name of the Wind/", "adopted folder, 14 parts")
add("notw", "audiobook", [f"The Name of the Wind - {n:02d}.mp3" for n in range(1, 15)],
    dict(title="The Name of the Wind", authors="Patrick Rothfuss (11 of 14 parts); Nick Podehl (3 of 14 parts)",
         year=2009, duration="27:55"),
    dict(title="The Name of the Wind", authors="Patrick Rothfuss"),
    [("a_notw", .87), ("b_notw", .62)], "parts_disagree",
    "Parts 3, 7 and 12 carry the narrator in the author tag. One candidate is the book, not the audiobook.")

# --- ebooks
single("Drop folder", "dune_final_v2.epub", "book", dict(), dict(title="dune final v2"),
       [("b_dune", .62), ("b_dune_messiah", .31)], "no_embedded")
single("Drop folder", "Weir, Andy - Project Hail Mary.epub", "book",
       dict(title="Project Hail Mary", authors="Andy Weir", year=2021),
       dict(title="Project Hail Mary", authors="Andy Weir"), [("b_phm", .96)], "no_identifier")
single("Usenet grab", "The Martian - Andy Weir.epub", "book",
       dict(title="The Martian", authors="Andy Weir", year=2014),
       dict(title="The Martian", authors="Andy Weir"), [("b_martian", .93)], "no_identifier")
single("Drop folder", "mistborn-the-final-empire.epub", "book",
       dict(title="Mistborn: The Final Empire", authors="Brandon Sanderson", series="Mistborn", pos=1),
       dict(title="mistborn the final empire"), [("b_mistborn", .92)], "no_identifier")
single("Drop folder", "Words of Radiance.epub", "book",
       dict(title="Words of Radiance (The Stormlight Archive, Book 2)", authors="Brandon Sanderson"),
       dict(title="Words of Radiance"), [("b_wor", .91), ("b_wok", .35)], "no_identifier")
single("Upload", "Neuromancer.epub", "book",
       dict(title="Neuromancer", authors="William Gibson", year=1984),
       dict(title="Neuromancer"), [("b_neuromancer", .95)], "no_identifier")
single("Upload", "Piranesi.epub", "book",
       dict(title="Piranesi", authors="Susanna Clarke", year=2020),
       dict(title="Piranesi"), [("b_piranesi", .95)], "no_identifier")
single("Drop folder", "the-left-hand-of-darkness_LeGuin.epub", "book",
       dict(title="The Left Hand of Darkness", authors="Ursula K. Le Guin"),
       dict(title="the left hand of darkness", authors="LeGuin"), [("b_lhod", .90)], "no_identifier")
single("Drop folder", "A Wizard of Earthsea.epub", "book",
       dict(title="A Wizard of Earthsea", authors="Ursula K. Le Guin", series="Earthsea", pos=1),
       dict(title="A Wizard of Earthsea"), [("b_earthsea", .94), ("b_earthsea_quartet", .58)], "no_identifier")
single("Usenet grab", "Station Eleven.epub", "book",
       dict(title="Station Eleven", authors="Emily St. John Mandel", year=2014),
       dict(title="Station Eleven"), [("b_station11", .94)], "no_identifier")
single("Upload", "Circe.epub", "book",
       dict(title="Circe", authors="Madeline Miller", year=2018),
       dict(title="Circe"), [("b_circe", .95)], "no_identifier")
single("Drop folder", "The Fifth Season.epub", "book",
       dict(title="The Fifth Season", authors="N. K. Jemisin", series="The Broken Earth", pos=1),
       dict(title="The Fifth Season"), [("b_fifth_season", .93)], "no_identifier")
single("Drop folder", "Hyperion.epub", "book",
       dict(title="Hyperion", authors="Dan Simmons"),
       dict(title="Hyperion"), [("b_fall_hyperion", .66), ("b_hyperion", .64)], "candidates_tied",
       "The providers rank the sequel first.")
single("Drop folder", "Ender's Game.epub", "book",
       dict(title="Ender's Game", authors="Orson Scott Card", year=1985),
       dict(title="Ender's Game"), [("b_enders_shadow", .68), ("b_enders_game", .66)], "candidates_tied")
single("Usenet grab", "Remembrance_of_Earths_Past_1.epub", "book",
       dict(title="The Three-Body Problem", authors="Cixin Liu", year=2014),
       dict(title="remembrance of earths past 1"), [("b_3body", .81), ("b_darkforest", .30)], "no_identifier")
single("Drop folder", "snowcrash.epub", "book", dict(), dict(title="snowcrash"),
       [("b_snowcrash", .55)], "no_embedded")
single("Upload", "A Memory Called Empire.epub", "book",
       dict(title="A Memory Called Empire", authors="Arkady Martine", year=2019),
       dict(title="A Memory Called Empire"), [("b_memory_empire", .94)], "no_identifier")
single("Upload", "Jonathan Strange & Mr Norrell.epub", "book",
       dict(title="Jonathan Strange & Mr Norrell", authors="Susanna Clarke"),
       dict(title="Jonathan Strange & Mr Norrell"), [("b_jsmn", .92)], "no_identifier")
single("Drop folder", "Gone Girl (retail).epub", "book",
       dict(title="Gone Girl", authors="Gillian Flynn", year=2012),
       dict(title="Gone Girl"), [("b_gone_girl", .93)], "no_identifier")
single("Drop folder", "The Hobbit.epub", "book",
       dict(title="The Hobbit", authors="J.R.R. Tolkien", year=1937),
       dict(title="The Hobbit"), [("b_hobbit", .93)], "near_match_held",
       "Held: The Hobbit by J. R. R. Tolkien (book, 1 copy).")
single("Drop folder", "A Fire Upon the Deep.epub", "book",
       dict(title="A Fire Upon the Deep", authors="Vernor Vinge"),
       dict(title="A Fire Upon the Deep"), [], "no_candidate", "Open Library returned nothing; Hardcover timed out.")
single("Upload", "Annihilation.epub", "book",
       dict(title="Annihilation", authors="Jeff VanderMeer", year=2014),
       dict(title="Annihilation"), [("b_annihilation", .94)], "no_identifier")
single("Drop folder", "Family Cookbook v3 (scanned).pdf", "book",
       dict(title="Family Cookbook"), dict(title="Family Cookbook v3 scanned"), [], "no_candidate",
       "A household document: no provider will know it.")
single("Drop folder", "misc_stuff_old.epub", "book", dict(), dict(title="misc stuff old"), [], "no_embedded")

# --- audiobooks
single("Usenet grab", "Project Hail Mary (2021).m4b", "audiobook",
       dict(title="Project Hail Mary", authors="Andy Weir", narrator="Ray Porter", year=2021),
       dict(title="Project Hail Mary"), [("a_phm", .95)], "no_identifier")
single("Usenet grab", "The Martian - R.C. Bray.m4b", "audiobook",
       dict(title="The Martian", authors="Andy Weir", narrator="R. C. Bray"),
       dict(title="The Martian", narrator="R.C. Bray"), [("a_martian", .94)], "no_identifier")
single("Usenet grab", "Leviathan Wakes (Jefferson Mays) 64k.m4b", "audiobook",
       dict(title="Leviathan Wakes", authors="James S. A. Corey", narrator="Jefferson Mays"),
       dict(title="Leviathan Wakes", narrator="Jefferson Mays"), [("a_lw", .94)], "no_identifier")
single("Torrent", "Dune.m4b", "audiobook",
       dict(title="Dune", authors="Frank Herbert", duration="21:02"),
       dict(title="Dune"), [("a_dune_vance", .78), ("a_dune_cast", .77)], "candidates_tied",
       "Two editions with different narrators; only the duration separates them.")
single("Torrent", "The Hobbit - Rob Inglis.m4b", "audiobook",
       dict(title="The Hobbit", authors="J. R. R. Tolkien", narrator="Rob Inglis"),
       dict(title="The Hobbit", narrator="Rob Inglis"), [("a_hobbit_serkis", .86), ("a_hobbit_inglis", .85)],
       "candidates_tied")
single("Usenet grab", "The Way of Kings.m4b", "audiobook",
       dict(title="The Way of Kings", authors="Brandon Sanderson", narrator="Michael Kramer; Kate Reading"),
       dict(title="The Way of Kings"), [("a_wok", .93)], "no_identifier")
single("Upload", "Circe - Perdita Weeks.m4b", "audiobook",
       dict(title="Circe", authors="Madeline Miller", narrator="Perdita Weeks"),
       dict(title="Circe", narrator="Perdita Weeks"), [("a_circe", .95)], "no_identifier")
single("Upload", "The Fifth Season (Robin Miles).m4b", "audiobook",
       dict(title="The Fifth Season", authors="N. K. Jemisin", narrator="Robin Miles"),
       dict(title="The Fifth Season", narrator="Robin Miles"), [("a_fifth_season", .94)], "no_identifier")
single("Torrent", "Three Body Problem audiobook.m4b", "audiobook",
       dict(title="The Three-Body Problem", authors="Cixin Liu", narrator="Luke Daniels"),
       dict(title="three body problem"), [("a_3body", .90)], "no_identifier")
single("Upload", "Piranesi_audio.m4b", "audiobook",
       dict(title="Piranesi", authors="Susanna Clarke", narrator="Chiwetel Ejiofor"),
       dict(title="Piranesi"), [("a_piranesi", .94)], "no_identifier")
single("Drop folder", "track01.mp3", "audiobook", dict(), dict(title="track01"), [], "no_embedded",
       "Three untagged mp3 files in a folder named 'new'.")
