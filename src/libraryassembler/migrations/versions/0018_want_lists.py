"""Want lists and their entries (spec 3 and 4.7, slice 9, #215).

Revision ID: 0018
Revises: 0017
"""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "want_list",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.String(length=200), nullable=True),
        sa.Column("confirmed_by_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_want_list")),
    )
    op.create_index(op.f("ix_want_list_state"), "want_list", ["state"])
    op.create_table(
        "want_list_entry",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("list_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("raw", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("authors", sa.Text(), nullable=False),
        sa.Column("isbn", sa.String(length=13), nullable=True),
        sa.Column("asin", sa.String(length=10), nullable=True),
        sa.Column("bucket", sa.String(length=14), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=True),
        sa.Column("reason_code", sa.String(length=60), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("alternative", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["list_id"], ["want_list.id"], name=op.f("fk_want_list_entry_list_id_want_list")),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], name=op.f("fk_want_list_entry_media_id_media")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_want_list_entry")),
    )
    for column in ("list_id", "media_id", "bucket", "state"):
        op.create_index(op.f(f"ix_want_list_entry_{column}"), "want_list_entry", [column])


def downgrade() -> None:
    for column in ("state", "bucket", "media_id", "list_id"):
        op.drop_index(op.f(f"ix_want_list_entry_{column}"), table_name="want_list_entry")
    op.drop_table("want_list_entry")
    op.drop_index(op.f("ix_want_list_state"), table_name="want_list")
    op.drop_table("want_list")
