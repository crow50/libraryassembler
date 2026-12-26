"""Grabs and the state of each search (spec 3 and 4.6, slice 8, #203).

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "grab",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("release_id", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.Integer(), nullable=True),
        sa.Column("handle", sa.Text(), nullable=True),
        sa.Column("intent", sa.String(length=10), nullable=False),
        sa.Column("target_copy_id", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("held", sa.Boolean(), nullable=False),
        sa.Column("reason_code", sa.String(length=60), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("forced", sa.Boolean(), nullable=False),
        sa.Column("counted", sa.Boolean(), nullable=False),
        sa.Column("requested_by", sa.String(length=200), nullable=False),
        sa.Column("arrival_id", sa.Integer(), nullable=True),
        sa.Column("last_progress", sa.Float(), nullable=False),
        sa.Column("last_progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], name=op.f("fk_grab_media_id_media")),
        sa.ForeignKeyConstraint(["release_id"], ["release.id"], name=op.f("fk_grab_release_id_release")),
        sa.ForeignKeyConstraint(["client_id"], ["download_client.id"], name=op.f("fk_grab_client_id_download_client")),
        sa.ForeignKeyConstraint(["arrival_id"], ["arrival.id"], name=op.f("fk_grab_arrival_id_arrival")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_grab")),
    )
    for column in ("media_id", "release_id", "client_id", "arrival_id", "state"):
        op.create_index(op.f(f"ix_grab_{column}"), "grab", [column])
    op.create_table(
        "search_status",
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("last_searched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_search_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backoff_step", sa.Integer(), nullable=False),
        sa.Column("retry_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attention_code", sa.String(length=60), nullable=True),
        sa.Column("attention_details", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], name=op.f("fk_search_status_media_id_media")),
        sa.PrimaryKeyConstraint("media_id", name=op.f("pk_search_status")),
    )


def downgrade() -> None:
    op.drop_table("search_status")
    for column in ("state", "arrival_id", "client_id", "release_id", "media_id"):
        op.drop_index(op.f(f"ix_grab_{column}"), table_name="grab")
    op.drop_table("grab")
