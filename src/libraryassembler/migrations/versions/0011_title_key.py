"""A comparing key for a media's title, so identification can find the same title written another way (#145).

Revision ID: 0011
Revises: 0010
"""
import re
import unicodedata

from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def _key_of(text: str) -> str:
    """A copy of ``library.names.key_of`` as it was when this was written: a migration must not change with the code."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    words = re.sub(r"[\W_]+", " ", folded).split()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def upgrade() -> None:
    op.add_column("media", sa.Column("title_key", sa.String(length=500), nullable=False, server_default=""))
    op.create_index(op.f("ix_media_title_key"), "media", ["title_key"])
    connection = op.get_bind()
    media = sa.table("media", sa.column("id", sa.Integer), sa.column("title", sa.String), sa.column("title_key",
                                                                                                    sa.String))
    for row in connection.execute(sa.select(media.c.id, media.c.title)).all():
        connection.execute(media.update().where(media.c.id == row.id).values(title_key=_key_of(row.title)))


def downgrade() -> None:
    op.drop_index(op.f("ix_media_title_key"), table_name="media")
    with op.batch_alter_table("media") as batch:
        batch.drop_column("title_key")
