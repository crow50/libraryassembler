"""Members: the people of the household, with their role and the counter that voids their old sessions (#84).

Revision ID: 0003
Revises: 0002

A member is never deleted: removing one sets ``removed_at`` and clears the password hash, because the provenance
spine and the tables that follow point at the row. A name is unique only among members who are still here, with a
partial unique index, which both SQLite and PostgreSQL support.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("name_key", sa.String(length=300), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("session_counter", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("removed_at IS NOT NULL OR password_hash IS NOT NULL",
                           name=op.f("ck_member_active_members_have_a_password")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_member")),
    )
    op.create_index("uq_member_name_key_while_active", "member", ["name_key"], unique=True,
                    sqlite_where=sa.text("removed_at IS NULL"), postgresql_where=sa.text("removed_at IS NULL"))


def downgrade() -> None:
    op.drop_index("uq_member_name_key_while_active", table_name="member")
    op.drop_table("member")
