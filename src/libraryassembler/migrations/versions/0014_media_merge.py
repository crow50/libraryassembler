"""A media merged into another stays as a row that points at its survivor (spec 4.10, slice 7, #190).

Revision ID: 0014
Revises: 0013
"""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("media") as batch:
        batch.add_column(sa.Column("merged_into_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("merged_activity_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("merge_record", sa.JSON(), nullable=True))
        batch.create_foreign_key(op.f("fk_media_merged_into_id_media"), "media", ["merged_into_id"], ["id"])
        batch.create_foreign_key(op.f("fk_media_merged_activity_id_activity"), "activity", ["merged_activity_id"],
                                 ["id"])
        batch.create_index(op.f("ix_media_merged_into_id"), ["merged_into_id"])


def downgrade() -> None:
    with op.batch_alter_table("media") as batch:
        batch.drop_index(op.f("ix_media_merged_into_id"))
        batch.drop_constraint(op.f("fk_media_merged_activity_id_activity"), type_="foreignkey")
        batch.drop_constraint(op.f("fk_media_merged_into_id_media"), type_="foreignkey")
        batch.drop_column("merge_record")
        batch.drop_column("merged_activity_id")
        batch.drop_column("merged_at")
        batch.drop_column("merged_into_id")
