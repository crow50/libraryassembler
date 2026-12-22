"""The provenance spine: agents, activities, entities, their relations and the journal (ADR 0003, ADR 0009).

Revision ID: 0002
Revises: 0001

It is the first migration after the baseline and lands before any other, because the spine's shape is the hardest
to change later. Portable SQL only (ADR 0004): plain types, named constraints, no server defaults, and the closed
sets (kinds, outcomes, roles) are kept in code, not in the database, so adding one needs no migration.
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("reference", sa.String(length=200), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("acted_on_behalf_of_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(kind = 'api_key' AND acted_on_behalf_of_id IS NOT NULL) "
            "OR (kind <> 'api_key' AND acted_on_behalf_of_id IS NULL)",
            name=op.f("ck_agent_delegation_is_for_api_keys"),
        ),
        sa.CheckConstraint("acted_on_behalf_of_id <> id", name=op.f("ck_agent_not_its_own_delegate")),
        sa.ForeignKeyConstraint(["acted_on_behalf_of_id"], ["agent.id"],
                                name=op.f("fk_agent_acted_on_behalf_of_id_agent")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent")),
        sa.UniqueConstraint("kind", "reference", name=op.f("uq_agent_kind_reference")),
    )
    op.create_index(op.f("ix_agent_acted_on_behalf_of_id"), "agent", ["acted_on_behalf_of_id"])

    op.create_table(
        "activity",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("through", sa.String(length=12), nullable=False),
        sa.Column("reason_code", sa.String(length=80), nullable=True),
        sa.Column("reason_details", sa.JSON(), nullable=True),
        sa.Column("invalidated_by_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name=op.f("ck_activity_ends_after_it_starts")),
        sa.CheckConstraint("reason_code IS NOT NULL OR reason_details IS NULL",
                           name=op.f("ck_activity_details_need_a_reason")),
        sa.CheckConstraint("invalidated_by_id <> id", name=op.f("ck_activity_not_its_own_undo")),
        sa.ForeignKeyConstraint(["invalidated_by_id"], ["activity.id"],
                                name=op.f("fk_activity_invalidated_by_id_activity")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity")),
    )
    op.create_index(op.f("ix_activity_started_at"), "activity", ["started_at"])
    op.create_index(op.f("ix_activity_invalidated_by_id"), "activity", ["invalidated_by_id"])
    op.create_index("ix_activity_kind_started_at", "activity", ["kind", "started_at"])

    op.create_table(
        "entity",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.String(length=200), nullable=True),
        sa.Column("attributes", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("generated_by_id", sa.Integer(), nullable=True),
        sa.Column("invalidated_by_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["generated_by_id"], ["activity.id"], name=op.f("fk_entity_generated_by_id_activity")),
        sa.ForeignKeyConstraint(["invalidated_by_id"], ["activity.id"],
                                name=op.f("fk_entity_invalidated_by_id_activity")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_entity")),
    )
    op.create_index(op.f("ix_entity_generated_by_id"), "entity", ["generated_by_id"])
    op.create_index(op.f("ix_entity_invalidated_by_id"), "entity", ["invalidated_by_id"])
    op.create_index("ix_entity_kind_subject_id", "entity", ["kind", "subject_id"])

    op.create_table(
        "association",
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("agent_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.ForeignKeyConstraint(["activity_id"], ["activity.id"], name=op.f("fk_association_activity_id_activity")),
        sa.ForeignKeyConstraint(["agent_id"], ["agent.id"], name=op.f("fk_association_agent_id_agent")),
        sa.PrimaryKeyConstraint("activity_id", "agent_id", "role", name=op.f("pk_association")),
    )
    op.create_index(op.f("ix_association_agent_id"), "association", ["agent_id"])

    op.create_table(
        "usage",
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["activity_id"], ["activity.id"], name=op.f("fk_usage_activity_id_activity")),
        sa.ForeignKeyConstraint(["entity_id"], ["entity.id"], name=op.f("fk_usage_entity_id_entity")),
        sa.PrimaryKeyConstraint("activity_id", "entity_id", name=op.f("pk_usage")),
    )
    op.create_index(op.f("ix_usage_entity_id"), "usage", ["entity_id"])

    op.create_table(
        "derivation",
        sa.Column("generated_entity_id", sa.Integer(), nullable=False),
        sa.Column("used_entity_id", sa.Integer(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("generated_entity_id <> used_entity_id", name=op.f("ck_derivation_not_derived_from_itself")),
        sa.ForeignKeyConstraint(["generated_entity_id"], ["entity.id"],
                                name=op.f("fk_derivation_generated_entity_id_entity")),
        sa.ForeignKeyConstraint(["used_entity_id"], ["entity.id"], name=op.f("fk_derivation_used_entity_id_entity")),
        sa.ForeignKeyConstraint(["activity_id"], ["activity.id"], name=op.f("fk_derivation_activity_id_activity")),
        sa.PrimaryKeyConstraint("generated_entity_id", "used_entity_id", name=op.f("pk_derivation")),
    )
    op.create_index(op.f("ix_derivation_used_entity_id"), "derivation", ["used_entity_id"])
    op.create_index(op.f("ix_derivation_activity_id"), "derivation", ["activity_id"])

    op.create_table(
        "attribution",
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("agent_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["entity_id"], ["entity.id"], name=op.f("fk_attribution_entity_id_entity")),
        sa.ForeignKeyConstraint(["agent_id"], ["agent.id"], name=op.f("fk_attribution_agent_id_agent")),
        sa.PrimaryKeyConstraint("entity_id", "agent_id", name=op.f("pk_attribution")),
    )
    op.create_index(op.f("ix_attribution_agent_id"), "attribution", ["agent_id"])

    op.create_table(
        "journal_entry",
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("destination_path", sa.Text(), nullable=False),
        sa.Column("temp_path", sa.Text(), nullable=True),
        sa.Column("method", sa.String(length=12), nullable=False),
        sa.Column("expected_size", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.ForeignKeyConstraint(["activity_id"], ["activity.id"], name=op.f("fk_journal_entry_activity_id_activity")),
        sa.PrimaryKeyConstraint("activity_id", name=op.f("pk_journal_entry")),
    )
    op.create_index("ix_journal_entry_state", "journal_entry", ["state"])


def downgrade() -> None:
    # The reverse of upgrade, children before the tables they point at.
    for table in ("journal_entry", "attribution", "derivation", "usage", "association", "entity", "activity", "agent"):
        op.drop_table(table)
