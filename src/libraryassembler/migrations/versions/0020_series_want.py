"""The household wants the whole of a series in one format (#232).

Revision ID: 0020
Revises: 0019
"""
from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "series_want",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["series_id"], ["series.id"], name=op.f("fk_series_want_series_id_series")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_series_want")),
        sa.UniqueConstraint("series_id", "kind", name="uq_series_want_series_id_kind"),
    )
    op.create_index(op.f("ix_series_want_series_id"), "series_want", ["series_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_series_want_series_id"), table_name="series_want")
    op.drop_table("series_want")
