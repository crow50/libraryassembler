"""A media merged into another stays as a row that points at its survivor (spec 4.10, slice 7, #190).

Revision ID: 0014
Revises: 0013

SQLite cannot add a foreign key to an existing table except in ``ADD COLUMN``, and Alembic's batch mode rebuilds the
table instead (``DROP TABLE media``), which the database refuses once any row refers to a media. So on SQLite the two
foreign-key columns are added with ``ALTER TABLE ... ADD COLUMN ... REFERENCES``, which keeps every row where it is.
PostgreSQL adds the columns and then the named constraints.
"""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        op.execute("ALTER TABLE media ADD COLUMN merged_into_id INTEGER REFERENCES media (id)")
        op.execute("ALTER TABLE media ADD COLUMN merged_activity_id INTEGER REFERENCES activity (id)")
    else:
        op.add_column("media", sa.Column("merged_into_id", sa.Integer(), nullable=True))
        op.add_column("media", sa.Column("merged_activity_id", sa.Integer(), nullable=True))
        op.create_foreign_key(op.f("fk_media_merged_into_id_media"), "media", "media", ["merged_into_id"], ["id"])
        op.create_foreign_key(op.f("fk_media_merged_activity_id_activity"), "media", "activity",
                              ["merged_activity_id"], ["id"])
    op.add_column("media", sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("media", sa.Column("merge_record", sa.JSON(), nullable=True))
    op.create_index(op.f("ix_media_merged_into_id"), "media", ["merged_into_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_media_merged_into_id"), table_name="media")
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint(op.f("fk_media_merged_activity_id_activity"), "media", type_="foreignkey")
        op.drop_constraint(op.f("fk_media_merged_into_id_media"), "media", type_="foreignkey")
    # SQLite rebuilds the table to drop a column that has a foreign key, so a downgrade there is for an empty library.
    with op.batch_alter_table("media") as batch:
        batch.drop_column("merge_record")
        batch.drop_column("merged_at")
        batch.drop_column("merged_activity_id")
        batch.drop_column("merged_into_id")
