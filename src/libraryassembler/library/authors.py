"""An author's works: every media that credits them (spec section 5, #157).

Authors are text on a media, not records (spec 4.5), so an author page is a search: the media whose credited names,
compared the way identification compares them (case, punctuation and a leading "The" do not matter), include the name.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Media, SeriesMembership
from .names import key_of


@dataclass(frozen=True, slots=True)
class AuthorPage:
    #: The name as most of the works spell it; the name asked for if there are none.
    name: str
    works: list[Media]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def works_of(session: Session, name: str) -> AuthorPage:
    """The media crediting ``name``, books before audiobooks then by title."""
    asked = " ".join((name or "").split())[:200]
    wanted = key_of(asked)
    if not wanted:
        return AuthorPage(asked, [])
    # A cheap narrowing by the longest word, then the exact comparison in Python (names are short, libraries modest).
    longest = max(wanted.split(), key=len)
    candidates = session.scalars(
        select(Media).where(func.lower(Media.authors).like(f"%{_escape(longest)}%", escape="\\"),
                            Media.merged_into_id.is_(None))
        .options(selectinload(Media.copies), selectinload(Media.series_memberships).selectinload(
            SeriesMembership.series))).all()
    works = [media for media in candidates if wanted in {key_of(author) for author in media.author_names}]
    works.sort(key=lambda media: (media.kind != "book", media.title_key, media.id))
    spellings = Counter(author for media in works for author in media.author_names if key_of(author) == wanted)
    return AuthorPage(spellings.most_common(1)[0][0] if spellings else asked, works)


__all__ = ["AuthorPage", "works_of"]
