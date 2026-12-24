"""The naming template and path rules (spec 4.9, #146), without a disk."""
from __future__ import annotations

import pytest
from libraryassembler.library import layout


def test_a_component_is_nfc_with_illegal_characters_replaced_and_no_trailing_dots_or_spaces():
    assert layout.component("AC/DC: Back in Black?") == "AC_DC_ Back in Black_"
    assert layout.component("  Title... ") == "Title"
    assert layout.component("é") == "é"  # decomposed becomes composed, not ASCII-folded
    assert layout.component("Ünïcödé — ok") == "Ünïcödé — ok"
    assert layout.component("a\x00b\tc") == "a_b_c"


@pytest.mark.parametrize("text", ["", "   ", "...", ".", "..", "///"])
def test_a_name_that_cleans_to_nothing_is_the_replacement_never_empty_or_a_dot(text):
    assert layout.component(text) in ("_", "___")
    assert layout.component(text) not in ("", ".", "..")


def test_a_component_is_capped_in_bytes_without_cutting_a_character_in_half():
    long = "é" * 150  # 300 bytes
    capped = layout.component(long)

    assert len(capped.encode("utf-8")) <= layout.COMPONENT_BYTES
    assert capped == "é" * 100 and capped.encode("utf-8").decode("utf-8") == capped
    assert layout.cap("abc", 2) == "ab" and layout.cap("日本語", 7) == "日本"


def test_the_author_folder_is_first_last_from_the_first_credited_author():
    assert layout.author_folder(["Brandon Sanderson", "Robert Jordan"]) == "Brandon Sanderson"
    assert layout.author_folder(["Sanderson, Brandon"]) == "Brandon Sanderson"
    assert layout.author_folder(["Martin Luther King, Jr."]) == "Martin Luther King, Jr."
    assert layout.author_folder(["", "  ", "Second"]) == "Second"
    assert layout.author_folder([]) == layout.UNKNOWN_AUTHOR == "Unknown Author"


def test_a_place_in_a_series_is_zero_padded_and_keeps_its_fraction():
    places = (None, 1, 2.0, 1.5, 12, 100, 0.5)

    assert [layout.padded(value) for value in places] == ["", "01", "02", "01.5", "12", "100", "00.5"]


def test_the_default_template_is_author_then_title():
    assert layout.render("{Author}/{Title}", {"Author": "Brandon Sanderson", "Title": "The Way of Kings"}) == [
        "Brandon Sanderson", "The Way of Kings"]


def test_a_token_with_no_value_leaves_its_folder_out_and_tidies_what_it_leaves():
    values = {"Author": "A", "Title": "T", "Series": "", "Year": "", "Narrator": "N"}

    assert layout.render("{Author}/{Series}/{Title}", values) == ["A", "T"]
    assert layout.render("{Author}/{Title} ({Year})", values) == ["A", "T"]
    assert layout.render("{Author}/{Title} [{Narrator}] ({Year})", values) == ["A", "T [N]"]
    assert layout.render("{Author}/{Series} - {Title}", values) == ["A", "T"]
    assert layout.render("{Author}/{Series}/{Year}", values) == ["A"]
    assert layout.render("{Series}", {"Title": "Only Title", "Series": ""}) == ["Only Title"]


def test_values_with_illegal_characters_are_made_safe_inside_the_template():
    assert layout.render("{Author}/{Title}", {"Author": "A/B", "Title": "What: Why?"}) == ["A_B", "What_ Why_"]


def test_an_ebook_file_is_title_dash_author_dot_extension_and_stays_within_the_limit():
    name = layout.file_name("The Way of Kings", "Brandon Sanderson", "EPUB")

    assert name == "The Way of Kings - Brandon Sanderson.epub"
    long = layout.file_name("T" * 300, "A", "epub")
    assert len(long.encode()) <= layout.COMPONENT_BYTES and long.endswith(".epub")


def test_a_second_copy_is_told_apart_by_narrator_then_year_then_format_then_together():
    assert layout.sibling_names("Dune", narrator="Scott Brick", year="2007", format="m4b") == [
        "Dune (Scott Brick)", "Dune (2007)", "Dune (m4b)", "Dune (Scott Brick, 2007)", "Dune (Scott Brick, m4b)",
        "Dune (2007, m4b)", "Dune (Scott Brick, 2007, m4b)"]
    assert layout.sibling_names("Dune", format="epub") == ["Dune (epub)"]
    assert layout.sibling_names("Dune") == []


def test_a_name_is_taken_whatever_its_case_and_none_free_is_none():
    assert layout.free_name(["Dune", "Dune (epub)"], ["dune"]) == "Dune (epub)"
    assert layout.free_name(["Dune"], ["DUNE", "other"]) is None
    assert layout.free_name(["Dune"], []) == "Dune"
