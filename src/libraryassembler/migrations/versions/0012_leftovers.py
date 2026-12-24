"""Leftovers: files an arrival left behind, kept for the retention period (spec 4.8, slice 6, #154).

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "leftover",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("arrival_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("relative", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("moved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["arrival_id"], ["arrival.id"], name=op.f("fk_leftover_arrival_id_arrival")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_leftover")),
    )
    op.create_index(op.f("ix_leftover_arrival_id"), "leftover", ["arrival_id"])
    op.create_index(op.f("ix_leftover_moved_at"), "leftover", ["moved_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_leftover_moved_at"), table_name="leftover")
    op.drop_index(op.f("ix_leftover_arrival_id"), table_name="leftover")
    op.drop_table("leftover")
