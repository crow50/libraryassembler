"""The kinds of media: a book and an audiobook, a closed set in code (spec section 3, ADR 0001)."""
from __future__ import annotations

from enum import StrEnum


class MediaKind(StrEnum):
    BOOK = "book"
    AUDIOBOOK = "audiobook"

    @property
    def label(self) -> str:
        """How the settings and the reasons name it: Books, Audiobooks."""
        return "Books" if self is MediaKind.BOOK else "Audiobooks"

    @property
    def plural(self) -> str:
        """How the pages name the tab and its banner, to match the Ebook and Audiobook badges: Ebooks, Audiobooks."""
        return "Ebooks" if self is MediaKind.BOOK else "Audiobooks"

    @property
    def noun(self) -> str:
        """How a sentence names one: an ebook, an audiobook."""
        return "ebook" if self is MediaKind.BOOK else "audiobook"


__all__ = ["MediaKind"]
