"""The metadata provider cache (spec 4.4, slice 4, #142).

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_record",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("lookup_key", sa.String(length=300), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_record")),
    )
    op.create_index("ix_provider_record_lookup", "provider_record", ["provider", "lookup_key", "retrieved_at"])


def downgrade() -> None:
    op.drop_index("ix_provider_record_lookup", table_name="provider_record")
    op.drop_table("provider_record")
