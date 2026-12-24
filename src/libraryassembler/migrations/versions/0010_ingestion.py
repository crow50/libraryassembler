"""Arrivals, items and item files (spec 3 and 4.8, slice 6, #144).

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "arrival",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["activity_id"], ["activity.id"], name=op.f("fk_arrival_activity_id_activity")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_arrival")),
    )
    op.create_table(
        "item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("arrival_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column("format", sa.String(length=20), nullable=False),
        sa.Column("reason_code", sa.String(length=60), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("media_id", sa.Integer(), nullable=True),
        sa.Column("copy_id", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["arrival_id"], ["arrival.id"], name=op.f("fk_item_arrival_id_arrival")),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], name=op.f("fk_item_media_id_media")),
        sa.ForeignKeyConstraint(["copy_id"], ["copy.id"], name=op.f("fk_item_copy_id_copy")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_item")),
    )
    op.create_index(op.f("ix_item_arrival_id"), "item", ["arrival_id"])
    op.create_index(op.f("ix_item_state"), "item", ["state"])
    op.create_index(op.f("ix_item_media_id"), "item", ["media_id"])
    op.create_index(op.f("ix_item_copy_id"), "item", ["copy_id"])
    op.create_table(
        "item_file",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["item_id"], ["item.id"], name=op.f("fk_item_file_item_id_item")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_item_file")),
        sa.UniqueConstraint("item_id", "position", name="uq_item_file_item_id_position"),
    )
    op.create_index(op.f("ix_item_file_item_id"), "item_file", ["item_id"])
    op.create_index(op.f("ix_item_file_content_hash"), "item_file", ["content_hash"])


def downgrade() -> None:
    op.drop_index(op.f("ix_item_file_content_hash"), table_name="item_file")
    op.drop_index(op.f("ix_item_file_item_id"), table_name="item_file")
    op.drop_table("item_file")
    op.drop_index(op.f("ix_item_copy_id"), table_name="item")
    op.drop_index(op.f("ix_item_media_id"), table_name="item")
    op.drop_index(op.f("ix_item_state"), table_name="item")
    op.drop_index(op.f("ix_item_arrival_id"), table_name="item")
    op.drop_table("item")
    op.drop_table("arrival")
