"""Releases seen and the blocklist (spec 3 and 4.6, slice 8, #202).

Revision ID: 0016
Revises: 0015
"""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "release",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("indexer_id", sa.Integer(), nullable=False),
        sa.Column("guid", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("link", sa.Text(), nullable=False),
        sa.Column("protocol", sa.String(length=10), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("published", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seeders", sa.Integer(), nullable=True),
        sa.Column("peers", sa.Integer(), nullable=True),
        sa.Column("infohash", sa.String(length=64), nullable=True),
        sa.Column("password", sa.Integer(), nullable=True),
        sa.Column("minimum_ratio", sa.Float(), nullable=True),
        sa.Column("minimum_seed_seconds", sa.Integer(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["indexer_id"], ["indexer.id"], name=op.f("fk_release_indexer_id_indexer")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_release")),
        sa.UniqueConstraint("indexer_id", "guid", name="uq_release_indexer_id_guid"),
    )
    op.create_index(op.f("ix_release_indexer_id"), "release", ["indexer_id"])
    op.create_table(
        "blocklist_entry",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("indexer_id", sa.Integer(), nullable=True),
        sa.Column("guid", sa.Text(), nullable=True),
        sa.Column("name_key", sa.String(length=500), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("release_name", sa.Text(), nullable=False),
        sa.Column("reason_code", sa.String(length=60), nullable=False),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("blocked_by", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(["indexer_id"], ["indexer.id"], name=op.f("fk_blocklist_entry_indexer_id_indexer")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_blocklist_entry")),
    )
    op.create_index(op.f("ix_blocklist_entry_indexer_id"), "blocklist_entry", ["indexer_id"])
    op.create_index(op.f("ix_blocklist_entry_name_key"), "blocklist_entry", ["name_key"])


def downgrade() -> None:
    op.drop_index(op.f("ix_blocklist_entry_name_key"), table_name="blocklist_entry")
    op.drop_index(op.f("ix_blocklist_entry_indexer_id"), table_name="blocklist_entry")
    op.drop_table("blocklist_entry")
    op.drop_index(op.f("ix_release_indexer_id"), table_name="release")
    op.drop_table("release")
