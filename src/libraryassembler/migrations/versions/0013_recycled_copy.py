"""The recycle area's record: a removed copy as it was, so it can be restored (spec 4.10, slice 7, #189).

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "recycled_copy",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("copy_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("format", sa.String(length=20), nullable=False),
        sa.Column("folder", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=True),
        sa.Column("edition_identifier", sa.String(length=100), nullable=True),
        sa.Column("publisher", sa.String(length=200), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("narrator", sa.String(length=200), nullable=True),
        sa.Column("runtime_seconds", sa.Integer(), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("recycle_path", sa.Text(), nullable=False),
        sa.Column("brought_by", sa.String(length=64), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_activity_id", sa.Integer(), nullable=True),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restored_activity_id", sa.Integer(), nullable=True),
        sa.Column("restored_copy_id", sa.Integer(), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason_code", sa.String(length=60), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], name=op.f("fk_recycled_copy_media_id_media")),
        sa.ForeignKeyConstraint(["removed_activity_id"], ["activity.id"],
                                name=op.f("fk_recycled_copy_removed_activity_id_activity")),
        sa.ForeignKeyConstraint(["restored_activity_id"], ["activity.id"],
                                name=op.f("fk_recycled_copy_restored_activity_id_activity")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recycled_copy")),
    )
    op.create_index(op.f("ix_recycled_copy_media_id"), "recycled_copy", ["media_id"])
    op.create_index(op.f("ix_recycled_copy_copy_id"), "recycled_copy", ["copy_id"])
    op.create_index("ix_recycled_copy_state_removed_at", "recycled_copy", ["state", "removed_at"])


def downgrade() -> None:
    op.drop_index("ix_recycled_copy_state_removed_at", table_name="recycled_copy")
    op.drop_index(op.f("ix_recycled_copy_copy_id"), table_name="recycled_copy")
    op.drop_index(op.f("ix_recycled_copy_media_id"), table_name="recycled_copy")
    op.drop_table("recycled_copy")
