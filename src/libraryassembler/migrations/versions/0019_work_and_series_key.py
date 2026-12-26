"""The provider work a media is a form of, and Open Library's key for a series (#230).

Revision ID: 0019
Revises: 0018

An ebook and an audiobook of one work are two media with the same ``work`` (an identifier names only one media, so the
work is not an identifier). Both columns are plain nullable columns, which SQLite adds in place: no table is rebuilt.
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media", sa.Column("work", sa.String(length=60), nullable=True))
    op.create_index(op.f("ix_media_work"), "media", ["work"])
    op.add_column("series", sa.Column("openlibrary_key", sa.String(length=20), nullable=True))
    op.create_index(op.f("uq_series_openlibrary_key"), "series", ["openlibrary_key"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("uq_series_openlibrary_key"), table_name="series")
    op.drop_index(op.f("ix_media_work"), table_name="media")
    with op.batch_alter_table("series") as batch:
        batch.drop_column("openlibrary_key")
    with op.batch_alter_table("media") as batch:
        batch.drop_column("work")
