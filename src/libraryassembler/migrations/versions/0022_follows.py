"""Follows and what each remembers about the works of its target (#244).

Revision ID: 0022
Revises: 0021
"""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "follow",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(length=10), nullable=False),
        sa.Column("provider_key", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("formats", sa.JSON(), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_ok", sa.Boolean(), nullable=False),
        sa.Column("last_sync_note", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_follow")),
    )
    op.create_index(op.f("ix_follow_target"), "follow", ["target"])
    op.create_index(op.f("ix_follow_provider_key"), "follow", ["provider_key"])
    op.create_index(op.f("ix_follow_state"), "follow", ["state"])
    op.create_table(
        "follow_entry",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("follow_id", sa.Integer(), nullable=False),
        sa.Column("work", sa.String(length=60), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("identity", sa.String(length=600), nullable=False),
        sa.Column("authors", sa.Text(), nullable=False),
        sa.Column("position", sa.Float(), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("record", sa.JSON(), nullable=False),
        sa.Column("origin", sa.String(length=10), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["follow_id"], ["follow.id"], name=op.f("fk_follow_entry_follow_id_follow")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_follow_entry")),
        sa.UniqueConstraint("follow_id", "work", name="uq_follow_entry_follow_id_work"),
    )
    op.create_index(op.f("ix_follow_entry_follow_id"), "follow_entry", ["follow_id"])
    op.create_index(op.f("ix_follow_entry_identity"), "follow_entry", ["identity"])
    op.create_index(op.f("ix_follow_entry_state"), "follow_entry", ["state"])


def downgrade() -> None:
    op.drop_table("follow_entry")
    op.drop_table("follow")
