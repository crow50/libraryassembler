"""Reading a want list: pasted lines and CSV, and keeping every row (#215, spec 4.7)."""
from __future__ import annotations

import pytest
from libraryassembler.api.schemas import PageParams
from libraryassembler.database import get_session_factory
from libraryassembler.library.models import Media
from libraryassembler.members import Acting, Role
from libraryassembler.provenance.recording import Actor
from libraryassembler.provenance.vocabulary import Through
from libraryassembler.refusal import Refusal
from libraryassembler.wantlists import parse, service
from sqlalchemy import select

ADMIN = Acting(Actor.member(1, "Ana"), Role.ADMIN, Through.WEB, 1)
SAM = Acting(Actor.member(2, "Sam"), Role.MEMBER, Through.WEB, 2)


def line(text, lean="title-author"):
    return parse.parse_line(text, lean)


# --- lines ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, title, authors", [
    ("The Way of Kings - Brandon Sanderson", "The Way of Kings", ("Brandon Sanderson",)),
    ("Brandon Sanderson - Elantris", "Elantris", ("Brandon Sanderson",)),
    ("Dune by Frank Herbert", "Dune", ("Frank Herbert",)),
    ("Good Omens by Neil Gaiman and Terry Pratchett", "Good Omens", ("Neil Gaiman", "Terry Pratchett")),
    ("Good Omens - Neil Gaiman & Terry Pratchett", "Good Omens", ("Neil Gaiman", "Terry Pratchett")),
    ("Left Hand of Darkness - Ursula K. Le Guin", "Left Hand of Darkness", ("Ursula K. Le Guin",)),
    ("J. R. R. Tolkien – The Hobbit", "The Hobbit", ("J. R. R. Tolkien",)),
    ("1. Emma - Jane Austen", "Emma", ("Jane Austen",)),
    ("- Emma - Jane Austen", "Emma", ("Jane Austen",)),
    ("  “Persuasion”  ", "Persuasion", ()),
    ("A Wizard of Earthsea - Ursula K. Le Guin; Someone Else", "A Wizard of Earthsea",
     ("Ursula K. Le Guin", "Someone Else")),
])
def test_a_line_in_any_of_the_forms_gives_its_title_and_authors(text, title, authors):
    found = line(text)

    assert (found.title, found.authors, found.problem) == (title, authors, None)


@pytest.mark.parametrize("text, isbn", [
    ("9780765326355", "9780765326355"),
    ("978-0-7653-2635-5", "9780765326355"),
    ("0-306-40615-2", "9780306406157"),
    ("ISBN 9780765326355", "9780765326355"),
    ("https://openlibrary.org/isbn/9780765326355", "9780765326355"),
])
def test_an_isbn_bare_or_in_an_open_library_address_is_normalised_to_isbn_13(text, isbn):
    found = line(text)

    assert (found.isbn, found.title, found.problem) == (isbn, None, None)


@pytest.mark.parametrize("text", [
    "B003P2WO5E", "b003p2wo5e",
    "https://www.audible.com/pd/The-Way-of-Kings-Audiobook/B003P2WO5E",
    "https://www.audible.co.uk/pd/B003P2WO5E?qid=1",
    "https://www.amazon.com/dp/B003P2WO5E/ref=x",
])
def test_an_asin_bare_or_in_an_audible_or_amazon_address_is_read(text):
    assert line(text).asin == "B003P2WO5E"


@pytest.mark.parametrize("text, said", [
    ("9780765326350", "not a valid ISBN"),
    ("https://example.com/book/1", "cannot read"),
    ("https://openlibrary.org/isbn/9780765326350", "ISBN in its address that is not valid"),
    ("https://openlibrary.org/works/OL45883W", "cannot read"),
])
def test_what_cannot_be_read_says_why_and_is_kept(text, said):
    found = line(text)

    assert found.problem and said in found.problem and found.raw == text


def test_a_word_of_ten_letters_is_a_title_not_an_asin():
    assert (line("Persuasion").asin, line("Persuasion").title) == (None, "Persuasion")
    assert line("Middlemarch").title == "Middlemarch"


def test_a_name_on_one_side_and_not_the_other_decides_that_line_whichever_way_the_list_leans():
    mixed = parse.parse_lines("Brandon Sanderson - Elantris\nThe Hobbit - J. R. R. Tolkien\nFrank Herbert - Dune")

    assert [(item.title, item.authors, item.alternative) for item in mixed] == [
        ("Elantris", ("Brandon Sanderson",), None), ("The Hobbit", ("J. R. R. Tolkien",), None),
        ("Dune", ("Frank Herbert",), None)]


def test_a_dashed_line_whose_two_sides_look_alike_is_read_the_way_the_list_leans_with_the_other_reading_kept():
    titles_first = parse.parse_lines("The Way of Kings - Brandon Sanderson\nDune - Frank Herbert\n"
                                     "Great Expectations - Charles Dickens")
    authors_first = parse.parse_lines("Brandon Sanderson - The Way of Kings\nFrank Herbert - Dune\n"
                                      "Charles Dickens - Great Expectations")

    a, b = titles_first[2], authors_first[2]

    # Both sides look like a name, so the lines that are clear decide, and the other reading is kept.
    other = ("Charles Dickens", ("Great Expectations",))
    assert (a.title, a.authors, a.alternative) == ("Great Expectations", ("Charles Dickens",), other)
    assert (b.title, b.authors, b.alternative) == ("Great Expectations", ("Charles Dickens",), other)


def test_blank_lines_are_skipped_and_every_other_line_keeps_its_place():
    found = parse.parse_lines("Emma - Jane Austen\n\n   \n9780765326355\nnot-an-isbn 1234\n")

    assert [item.raw for item in found] == ["Emma - Jane Austen", "9780765326355", "not-an-isbn 1234"]


def test_nothing_to_read_and_too_much_are_refused_with_their_reason():
    with pytest.raises(Refusal) as empty:
        parse.parse_lines("  \n\n")
    with pytest.raises(Refusal) as big:
        parse.parse_lines("\n".join(f"Book {n} - Someone Else" for n in range(parse.MAX_ENTRIES + 1)))

    assert empty.value.code == "wantlist_empty"
    assert big.value.code == "wantlist_too_big" and f"{parse.MAX_ENTRIES + 1} lines" in big.value.detail


# --- CSV --------------------------------------------------------------------------------------------------------------


CSV = "Title,Author,ISBN\nThe Way of Kings,Brandon Sanderson,9780765326355\nDune,Frank Herbert,\nBroken,,12345\n"


def test_a_csv_with_known_headers_is_mapped_by_them_and_read():
    table = parse.read_csv(CSV)
    roles = parse.guess_mapping(table.headers)

    rows = parse.from_csv(table, roles)

    assert (table.delimiter, roles) == (",", ["title", "author", "isbn"])
    assert [(r.title, r.authors, r.isbn) for r in rows[:2]] == [
        ("The Way of Kings", ("Brandon Sanderson",), "9780765326355"), ("Dune", ("Frank Herbert",), None)]
    assert rows[2].problem and "not a valid ISBN" in rows[2].problem and rows[2].title is None or rows[2].problem


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_the_delimiter_is_found(delimiter):
    text = delimiter.join(["Book", "Writer"]) + "\n" + delimiter.join(["Dune", "Frank Herbert"]) + "\n"

    table = parse.read_csv(text)

    assert table.delimiter == delimiter and parse.guess_mapping(table.headers) == ["title", "author"]


def test_headers_it_does_not_know_are_ignored_and_the_person_maps_them():
    table = parse.read_csv("Name of work,Who wrote it,Where\nDune,Frank Herbert,shelf 2\n")
    guessed = parse.guess_mapping(table.headers)

    assert guessed == ["ignore", "ignore", "ignore"] and not parse.mapping_is_usable(guessed)
    with pytest.raises(Refusal) as unmapped:
        parse.from_csv(table, guessed)
    assert unmapped.value.code == "wantlist_csv_mapping"
    rows = parse.from_csv(table, ["title", "author", "ignore"])
    assert (rows[0].title, rows[0].authors) == ("Dune", ("Frank Herbert",))


def test_a_url_column_gives_its_asin_and_a_row_with_nothing_to_go_on_is_kept_with_the_reason():
    table = parse.read_csv("Title,Link\n,https://www.audible.com/pd/Dune/B002V0QK4C\n,\nDune,https://example.com/x\n")

    rows = parse.from_csv(table, ["title", "url"])

    assert rows[0].asin == "B002V0QK4C" and rows[0].problem is None
    assert len(rows) == 2  # an entirely blank row is skipped by the reader
    assert rows[1].title == "Dune" and rows[1].problem is None  # a link it cannot read does not spoil a title


def test_a_header_only_file_or_a_bad_role_is_refused():
    with pytest.raises(Refusal) as short:
        parse.read_csv("Title,Author\n")
    with pytest.raises(Refusal) as roles:
        parse.from_csv(parse.read_csv("Title\nDune\n"), ["isbn", "title"])
    with pytest.raises(Refusal) as unknown:
        parse.from_csv(parse.read_csv("Title\nDune\n"), ["nonsense"])

    codes = (short.value.code, roles.value.code, unknown.value.code)
    assert codes == ("wantlist_csv_unreadable", "wantlist_csv_mapping", "wantlist_csv_mapping")


def test_a_file_with_a_byte_order_mark_or_latin_1_text_is_read():
    assert parse.read_csv("﻿Title,Author\nDune,Frank Herbert\n".encode("utf-8")).headers[0] == "Title"
    assert parse.read_csv("Title,Author\nEnsaio,José Saramago\n".encode("latin-1")).rows[0][1] == "José Saramago"


# --- the record -----------------------------------------------------------------------------------------------


@pytest.fixture
def session(ready_app):
    session = get_session_factory(ready_app)()
    yield session
    session.rollback()
    session.close()


def test_a_list_keeps_every_line_in_order_unparseable_ones_with_their_reason_and_wants_nothing(session):
    text = "The Way of Kings - Brandon Sanderson\n9780765326350\nB003P2WO5E\nhttps://example.com/x\nGreat Expectations"

    made = service.create_from_text(session, SAM, "book", text, name="  Winter reading  ")

    assert (made.name, made.kind, made.source) == ("Winter reading", "book", "paste")
    assert (made.state, made.created_by) == ("matching", "Sam")
    found = made.entries
    assert [entry.position for entry in found] == [1, 2, 3, 4, 5]
    assert [(entry.bucket, entry.state) for entry in found] == [
        ("pending", "open"), ("unparseable", "open"), ("pending", "open"), ("unparseable", "open"),
        ("pending", "open")]
    assert found[1].reason_code == "want_entry_unreadable" and "not a valid ISBN" in found[1].reason_details["problem"]
    assert found[1].raw == "9780765326350" and found[2].asin == "B003P2WO5E"
    assert (found[0].title, found[0].authors) == ("The Way of Kings", "Brandon Sanderson")
    assert service.counts(session, made.id) == {"pending": 3, "matched": 0, "held": 0, "wanted": 0, "ambiguous": 0,
                                                "unmatched": 0, "unverifiable": 0, "unparseable": 2}
    assert session.scalars(select(Media)).all() == []  # nothing is made or wanted by reading


def test_a_list_with_nothing_readable_goes_straight_to_review(session):
    made = service.create_from_text(session, SAM, "book", "9780765326350\nnonsense is not an isbn 12")

    assert made.state in ("matching", "review")
    only_bad = service.create_from_text(session, SAM, "book", "9780765326350")
    assert only_bad.state == "review" and service.open_count(session, only_bad.id) == 1


def test_a_list_made_from_a_csv_names_its_source_and_uses_the_mapping_given(session):
    made = service.create_from_csv(session, ADMIN, "audiobook", "Book,Who\nDune,Frank Herbert\n",
                                   roles=["title", "author"])

    assert (made.source, made.kind, made.name) == ("csv", "audiobook", f"Audiobooks list {made.id}")
    assert (made.entries[0].title, made.entries[0].authors) == ("Dune", "Frank Herbert")


def test_a_list_of_five_hundred_lines_keeps_every_row_in_order_and_pages(session):
    text = "\n".join(f"Book Number {n} - Person Name{n}" for n in range(1, 501))

    made = service.create_from_text(session, SAM, "book", text)

    assert len(made.entries) == 500 and [e.position for e in made.entries] == list(range(1, 501))
    first, cursor = service.entries(session, made.id, params=PageParams(limit=200))
    assert len(first) == 200 and cursor and first[0].title == "Book Number 1"
    second, cursor = service.entries(session, made.id, params=PageParams(limit=200, cursor=cursor))
    assert second[0].position == 201


def test_what_is_refused_is_refused_before_anything_is_written(session):
    for action in (lambda: service.create_from_text(session, SAM, "comic", "Dune"),
                   lambda: service.create_from_text(session, SAM, "book", "   "),
                   lambda: service.create_from_csv(session, SAM, "book", "Title\n"),
                   lambda: service.get(session, 99)):
        with pytest.raises(Refusal):
            action()
    assert service.lists(session) == []


def test_lists_are_listed_newest_first_and_a_bucket_filter_works(session):
    first = service.create_from_text(session, SAM, "book", "Dune - Frank Herbert")
    second = service.create_from_text(session, SAM, "book", "9780765326350\nEmma - Jane Austen")

    assert [item.id for item in service.lists(session)] == [second.id, first.id]
    only, _ = service.entries(session, second.id, bucket="unparseable")
    assert [entry.raw for entry in only] == ["9780765326350"]
