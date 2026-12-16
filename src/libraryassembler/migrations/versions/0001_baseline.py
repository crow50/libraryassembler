"""Baseline: the schema Alembic starts from (ADR 0004).

The decided model's tables arrive in later revisions. Migrations must stay
portable: no SQLite-only SQL, so they also run on PostgreSQL.
"""
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
