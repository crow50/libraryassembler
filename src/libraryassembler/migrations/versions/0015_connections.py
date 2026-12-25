"""Indexers, download clients and path mappings (spec 4.6, slice 8, #199).

Revision ID: 0015
Revises: 0014
"""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "indexer",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("protocol", sa.String(length=10), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("api_key", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("prowlarr_id", sa.Integer(), nullable=True),
        sa.Column("automatic", sa.Boolean(), nullable=False),
        sa.Column("interactive", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("seed_ratio", sa.Float(), nullable=True),
        sa.Column("seed_days", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("reason_code", sa.String(length=60), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("backoff_step", sa.Integer(), nullable=False),
        sa.Column("next_try", sa.DateTime(timezone=True), nullable=True),
        sa.Column("gone_from_prowlarr", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_indexer")),
        sa.UniqueConstraint("name", name=op.f("uq_indexer_name")),
    )
    op.create_index(op.f("ix_indexer_prowlarr_id"), "indexer", ["prowlarr_id"])
    op.create_table(
        "download_client",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("type", sa.String(length=12), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("api_key", sa.Text(), nullable=True),
        sa.Column("username", sa.String(length=200), nullable=True),
        sa.Column("password", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("reason_code", sa.String(length=60), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_download_client")),
        sa.UniqueConstraint("name", name=op.f("uq_download_client_name")),
    )
    op.create_table(
        "path_mapping",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.Integer(), nullable=False),
        sa.Column("client_path", sa.Text(), nullable=False),
        sa.Column("library_path", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["download_client.id"],
                                name=op.f("fk_path_mapping_client_id_download_client")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_path_mapping")),
    )
    op.create_index(op.f("ix_path_mapping_client_id"), "path_mapping", ["client_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_path_mapping_client_id"), table_name="path_mapping")
    op.drop_table("path_mapping")
    op.drop_table("download_client")
    op.drop_index(op.f("ix_indexer_prowlarr_id"), table_name="indexer")
    op.drop_table("indexer")
