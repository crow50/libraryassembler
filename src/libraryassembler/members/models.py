"""The member (spec 3, #84): a person in the household with their own login.

A member is never deleted. Removing one sets ``removed_at`` and clears the password hash, so nobody can sign in as
them, while their id and name stay: the provenance spine refers to a member by id and keeps their name, and tables
that come later (requests, API keys) point at the member row. A removed member's name can be taken again by a new
member, who is a different person with a different id.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, validates

from ..database import Base, UTCDateTime
from .roles import Role

#: The longest a member's name may be, in characters.
NAME_LENGTH = 100


def name_key(name: str) -> str:
    """What two names are compared by: the same letters in any case or Unicode form are the same name."""
    return unicodedata.normalize("NFKC", name).casefold()


class Member(Base):
    __tablename__ = "member"
    __table_args__ = (
        # The password hash goes when a member is removed; until then every member has one.
        CheckConstraint("removed_at IS NOT NULL OR password_hash IS NOT NULL", name="active_members_have_a_password"),
        # A name is unique among the members who are still here; a removed member's name can be taken again.
        Index("uq_member_name_key_while_active", "name_key", unique=True,
              sqlite_where=text("removed_at IS NULL"), postgresql_where=text("removed_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    #: As the member typed it (Unicode NFC). Also what they sign in with.
    name: Mapped[str] = mapped_column(String(NAME_LENGTH))
    #: ``name`` folded for comparing; see ``name_key``.
    name_key: Mapped[str] = mapped_column(String(NAME_LENGTH * 3))
    role: Mapped[str] = mapped_column(String(10))
    #: An argon2id hash (slice 1, sign-in). ``None`` once the member is removed.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    #: Every session carries the counter it was made under; raising it voids the older ones.
    session_counter: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    @validates("role")
    def _role(self, key: str, value: str) -> str:
        try:
            return Role(value).value
        except ValueError:
            raise ValueError(f"{value!r} is not a role; the set is closed: admin, member") from None

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN.value and self.removed_at is None

    @property
    def active(self) -> bool:
        return self.removed_at is None


__all__ = ["Member", "NAME_LENGTH", "name_key"]
