# flake8: noqa: F811  (the fixtures imported from other test modules are used by name)
"""Refresh details asks every switched-on provider that can answer for an identifier the media has (#266): Open Library
by the ISBN and Audnexus by the ASIN. Truth discovery picks; what a member set is kept."""
from __future__ import annotations

from libraryassembler.library import fields
from libraryassembler.library import media as media_service
from libraryassembler.metadata import service
from libraryassembler.metadata.providers import Record

from test_open_library import SAM, fake, library, provider_app


class Provider:
    def __init__(self, name, setting, takes, **record):
        self.name, self.setting, self.takes, self.record, self.calls = name, setting, frozenset(takes), record, []

    def _answer(self, kind, value):
        self.calls.append((kind, value))
        return Record(provider=self.name, title="Dune", authors=["Frank Herbert"], **self.record)

    def lookup_isbn(self, isbn):
        return self._answer("isbn", isbn)

    def lookup_asin(self, asin):
        return self._answer("asin", asin)

    def search(self, title, authors=""):
        return []


def test_a_media_with_an_isbn_and_an_asin_is_looked_up_at_both_providers_and_a_members_edit_is_kept(library):
    app, session = library
    books = Provider("Open Library", "open_library_enabled", {"isbn"}, publisher="Ace", year=1965,
                     identifiers=[("openlibrary", "OL1W")])
    audio = Provider("Audnexus", "audnexus_enabled", {"asin"}, narrators=["Scott Brick"], publisher="Macmillan Audio",
                     identifiers=[("asin", "B002V0QK4C")])
    app.extensions[service.EXTENSION_KEY] = [books, audio]
    media = media_service.create_media(session, SAM, kind="audiobook", title="Dune", authors=["Frank Herbert"],
                                       identifier_pairs=[("isbn", "9780306406157"), ("asin", "B002V0QK4C")])
    fields.edit(session, SAM, media.id, {"narrators": "Simon Vance"})

    done = service.refresh_media(session, SAM, media.id)

    assert books.calls == [("isbn", "9780306406157")] and audio.calls == [("asin", "B002V0QK4C")]
    assert done.provider == "Open Library and Audnexus" and "Open Library and Audnexus know this book." in done.say()
    assert fields.value_of(session, media, "narrators") == ["Simon Vance"]  # a hand edit stands against Audnexus
    assert fields.value_of(session, media, "year") == 1965  # what only one provider said is filled in
    assert fields.value_of(session, media, "publisher") in ("Ace", "Macmillan Audio")
