"""Series and series membership (spec 3 and 4.5, slice 4, #136).

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "series",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("name_key", sa.String(length=300), nullable=False),
        sa.Column("hardcover_id", sa.String(length=64), nullable=True),
        sa.Column("audnexus_asin", sa.String(length=10), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_series")),
        sa.UniqueConstraint("hardcover_id", name=op.f("uq_series_hardcover_id")),
        sa.UniqueConstraint("audnexus_asin", name=op.f("uq_series_audnexus_asin")),
    )
    op.create_index(op.f("ix_series_name_key"), "series", ["name_key"])
    op.create_table(
        "series_membership",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Float(), nullable=True),
        sa.Column("position_end", sa.Float(), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], name=op.f("fk_series_membership_media_id_media")),
        sa.ForeignKeyConstraint(["series_id"], ["series.id"], name=op.f("fk_series_membership_series_id_series")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_series_membership")),
        sa.UniqueConstraint("media_id", "series_id", name="uq_series_membership_media_id_series_id"),
    )
    op.create_index(op.f("ix_series_membership_media_id"), "series_membership", ["media_id"])
    op.create_index(op.f("ix_series_membership_series_id"), "series_membership", ["series_id"])
    op.create_index("uq_series_membership_one_primary", "series_membership", ["media_id"], unique=True,
                    sqlite_where=sa.text("is_primary"), postgresql_where=sa.text("is_primary"))


def downgrade() -> None:
    op.drop_index("uq_series_membership_one_primary", table_name="series_membership")
    op.drop_index(op.f("ix_series_membership_series_id"), table_name="series_membership")
    op.drop_index(op.f("ix_series_membership_media_id"), table_name="series_membership")
    op.drop_table("series_membership")
    op.drop_index(op.f("ix_series_name_key"), table_name="series")
    op.drop_table("series")
