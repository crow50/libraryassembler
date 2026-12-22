"""Failed attempts: the counts behind the slowdown of repeated failed sign-ins and API keys (#87).

Revision ID: 0004
Revises: 0003

One row per subject (an account name or a client address, under a scope), so a restart does not forget them.
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "failed_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_failed_attempts")),
        sa.UniqueConstraint("scope", "key", name=op.f("uq_failed_attempts_scope_key")),
    )
    op.create_index(op.f("ix_failed_attempts_last_failure_at"), "failed_attempts", ["last_failure_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_failed_attempts_last_failure_at"), table_name="failed_attempts")
    op.drop_table("failed_attempts")
