"""A grab that took a release for the whole of a wanted series remembers which (#226).

Revision ID: 0021
Revises: 0020
"""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("grab", sa.Column("bundle_of", sa.String(length=300), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("grab") as batch:
        batch.drop_column("bundle_of")
