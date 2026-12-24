"""The kinds of media: a book and an audiobook, a closed set in code (spec section 3, ADR 0001)."""
from __future__ import annotations

from enum import StrEnum


class MediaKind(StrEnum):
    BOOK = "book"
    AUDIOBOOK = "audiobook"

    @property
    def label(self) -> str:
        """How a page names it: Books, Audiobooks."""
        return "Books" if self is MediaKind.BOOK else "Audiobooks"

    @property
    def noun(self) -> str:
        """How a sentence names one: an ebook, an audiobook."""
        return "ebook" if self is MediaKind.BOOK else "audiobook"


__all__ = ["MediaKind"]
