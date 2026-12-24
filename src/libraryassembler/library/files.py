"""Giving a held file back (slice 6, #146): the path of one part of a copy, only if it is inside its kind's root."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..refusal import Refusal
from . import roots
from .kinds import MediaKind
from .models import Copy, Media, Part


def part_file(session: Session, copy_id: int, position: int) -> tuple[Path, str]:
    """``(path, download name)`` of a copy's part, or ``Refusal`` (``part_not_found``).

    The path is made from the root, the copy's folder and the part's own relative path, and is refused if it leaves
    the root or is not a file: the database is trusted, but a file is never served from outside the library.
    """
    row = session.execute(select(Part, Copy, Media).join(Copy, Copy.id == Part.copy_id)
                          .join(Media, Media.id == Copy.media_id)
                          .where(Part.copy_id == copy_id, Part.position == position)).first()
    missing = Refusal("part_not_found", {"copy_id": copy_id, "position": position})
    if row is None:
        raise missing
    part, copy, media = row
    root = roots.root_for(session, MediaKind(media.kind))
    if root is None or not copy.folder:
        raise missing
    path = (root / copy.folder / part.path).resolve()
    if not path.is_file() or not path.is_relative_to(root.resolve()):
        raise missing
    return path, path.name


__all__ = ["part_file"]
