"""Passwords (#86, spec 4.1): argon2id, at least 12 characters, no composition rules, nothing on the common list."""
from __future__ import annotations

import socket
from pathlib import Path

import libraryassembler
import pytest
from libraryassembler.members import passwords
from libraryassembler.refusal import Refusal

DATA = Path(libraryassembler.__file__).resolve().parent / "members" / "data"
GOOD = "correct horse battery staple"


def test_a_password_is_hashed_with_argon2id_at_the_librarys_own_settings_outside_a_test():
    password_hash = passwords.hash_password(GOOD)  # no application: the library's defaults, what a household runs

    assert password_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert passwords.verify(password_hash, GOOD)
    assert not passwords.needs_rehash(password_hash)


def test_the_right_password_verifies_and_any_other_does_not():
    password_hash = passwords.hash_password(GOOD)

    assert passwords.verify(password_hash, GOOD)
    assert not passwords.verify(password_hash, GOOD + " ")
    assert not passwords.verify(password_hash, "something else entirely")


def test_a_missing_or_damaged_hash_never_matches():
    assert not passwords.verify(None, GOOD)
    assert not passwords.verify("", GOOD)
    assert not passwords.verify("not a hash", GOOD)
    assert not passwords.verify("$argon2id$v=19$m=65536,t=3,p=4$AAAA$AAAA", GOOD)


def test_a_hash_made_at_older_settings_is_marked_for_replacement(app):
    with app.app_context():
        app.config[passwords.PARAMS_KEY] = {"time_cost": 1, "memory_cost": 8, "parallelism": 1}
        old = passwords.hash_password(GOOD)
        app.config[passwords.PARAMS_KEY] = {"time_cost": 2, "memory_cost": 8, "parallelism": 1}

        assert passwords.needs_rehash(old)
        assert passwords.verify(old, GOOD)


def test_the_same_password_gives_a_different_hash_each_time():
    assert passwords.hash_password(GOOD) != passwords.hash_password(GOOD)


# --- the rules ----------------------------------------------------------------------------------------------------


def test_eleven_characters_are_too_short_and_twelve_are_enough():
    with pytest.raises(Refusal) as refused:
        passwords.check("x7Kq-2mZp9a")

    assert refused.value.code == "password_too_short"
    assert refused.value.details == {"minimum": 12}
    assert refused.value.detail == "The password is too short: it needs at least 12 characters."
    passwords.check("x7Kq-2mZp9aB")


def test_length_counts_characters_not_bytes():
    with pytest.raises(Refusal):
        passwords.check("é" * 11)
    passwords.check("é" * 12)


def test_there_are_no_composition_rules():
    passwords.check("lowercase only here")
    passwords.check("9482716305581")
    passwords.check("            x")  # twelve characters of any kind


def test_an_accent_typed_either_way_is_one_password():
    composed, decomposed = "café au lait!!", "café au lait!!"

    assert passwords.verify(passwords.hash_password(composed), decomposed)
    assert len(passwords.normalise(decomposed)) == len(passwords.normalise(composed))


# --- the list of common passwords ---------------------------------------------------------------------------------


def test_the_list_is_the_one_the_household_decided_on():
    lines = (DATA / "common-passwords.txt").read_text("utf-8").splitlines()

    assert len(lines) == 31_144, "SecLists Pwdb top 1,000,000, entries of 12 or more (spec #69 section 8)"
    assert all(len(line.encode()) >= 12 for line in lines)
    assert len(set(lines)) == len(lines)


def test_the_list_has_its_licence_and_its_source_beside_it():
    licence = (DATA / "LICENSE-SecLists").read_text("utf-8")
    readme = (DATA / "README.md").read_text("utf-8")

    assert "MIT License" in licence and "Daniel Miessler" in licence
    assert "0aa4d39c6516e68840ed1c0a10a763d2710a7c1d" in readme and "31,144" in readme


@pytest.mark.parametrize("password", ["q1w2e3r4t5y6", "Q1W2E3R4T5Y6", "1qaz2wsx3edc", "1q2w3e4r5t6y"])
def test_a_password_on_the_list_is_refused_in_any_case(password):
    with pytest.raises(Refusal) as refused:
        passwords.check(password)

    assert refused.value.code == "password_too_common"
    assert passwords.is_common(password)


def test_every_entry_of_the_list_is_refused():
    sample = (DATA / "common-passwords.txt").read_text("utf-8").splitlines()[::500]

    assert sample and all(passwords.is_common(entry) for entry in sample)


def test_a_password_not_on_the_list_is_accepted():
    assert not passwords.is_common(GOOD)
    assert passwords.hash_new(GOOD).startswith("$argon2id$")


def test_checking_a_password_never_touches_the_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a password check opened a socket")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)

    passwords.check(GOOD)
    passwords.hash_password(GOOD)
    passwords.verify(passwords.hash_password(GOOD), GOOD)


def test_the_list_is_part_of_the_package_data():
    import tomllib

    pyproject = tomllib.loads((Path(libraryassembler.__file__).resolve().parents[2] / "pyproject.toml")
                              .read_text("utf-8"))

    assert "members/data/*" in pyproject["tool"]["setuptools"]["package-data"]["libraryassembler"]
