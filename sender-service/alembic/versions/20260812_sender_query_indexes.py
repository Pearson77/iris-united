"""Optimize sender list, delivery, and recurrence queries."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20260812_sender_query_indexes"
down_revision = "d9e4b2f70a13"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute(
        f"""
        DELETE FROM {SCHEMA}.broadcast_targets duplicate
        USING {SCHEMA}.broadcast_targets original
        WHERE duplicate.id > original.id
          AND duplicate.broadcast_id = original.broadcast_id
          AND duplicate.target_type = original.target_type
          AND duplicate.target_id = original.target_id
        """
    )
    op.execute(
        f"""
        DELETE FROM {SCHEMA}.broadcast_delivery_plan duplicate
        USING {SCHEMA}.broadcast_delivery_plan original
        WHERE duplicate.id > original.id
          AND duplicate.broadcast_id = original.broadcast_id
          AND duplicate.recipient_key = original.recipient_key
        """
    )

    op.create_unique_constraint(
        "uq_broadcast_target",
        "broadcast_targets",
        ["broadcast_id", "target_type", "target_id"],
        schema=SCHEMA,
    )
    op.create_unique_constraint(
        "uq_delivery_plan_recipient",
        "broadcast_delivery_plan",
        ["broadcast_id", "recipient_key"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_employee_roles_role_employee",
        "employee_roles",
        ["role_id", "employee_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcasts_created_id",
        "broadcasts",
        [sa.text("created_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcasts_kind_created",
        "broadcasts",
        ["kind", sa.text("created_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcasts_author_created",
        "broadcasts",
        ["created_by_id", sa.text("created_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcasts_status_created",
        "broadcasts",
        ["status", sa.text("created_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcast_subdivisions_scope",
        "broadcast_subdivisions",
        ["subdivision_id", "broadcast_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcast_log_broadcast_status_sent",
        "broadcast_log",
        ["broadcast_id", "status", sa.text("sent_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_delivery_plan_broadcast_order",
        "broadcast_delivery_plan",
        ["broadcast_id", "recipient_type", "recipient_name", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcast_buttons_broadcast_order",
        "broadcast_buttons",
        ["broadcast_id", "sort_order", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_button_responses_broadcast_created",
        "broadcast_button_responses",
        ["broadcast_id", sa.text("created_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_recurrences_due",
        "broadcast_recurrences",
        ["next_run_at"],
        schema=SCHEMA,
        postgresql_where=sa.text("is_active AND next_run_at IS NOT NULL"),
    )

    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        f"CREATE INDEX ix_broadcasts_title_trgm ON {SCHEMA}.broadcasts "
        "USING gin (title gin_trgm_ops)"
    )
    op.execute(
        f"CREATE INDEX ix_broadcasts_content_trgm ON {SCHEMA}.broadcasts "
        "USING gin (content gin_trgm_ops)"
    )

    for index_name in (
        "ix_roles_name",
        "ix_employees_max_user_id",
        "ix_conversations_max_chat_id",
        "ix_broadcasts_status",
        "ix_broadcasts_kind",
        "ix_broadcasts_created_by_id",
        "ix_broadcast_subdivisions_broadcast_id",
        "ix_broadcast_subdivisions_subdivision_id",
        "ix_broadcast_delivery_plan_status",
        "ix_broadcast_delivery_plan_recipient_key",
        "ix_broadcast_buttons_broadcast_id",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
    for table in ("broadcast_delivery_plan", "broadcast_log"):
        op.execute(
            f"ALTER TABLE {SCHEMA}.{table} SET "
            "(autovacuum_vacuum_scale_factor = 0.05, "
            "autovacuum_analyze_scale_factor = 0.02)"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in ("broadcast_delivery_plan", "broadcast_log"):
        op.execute(
            f"ALTER TABLE {SCHEMA}.{table} RESET "
            "(autovacuum_vacuum_scale_factor, autovacuum_analyze_scale_factor)"
        )
    for index_name in (
        "ix_broadcasts_content_trgm",
        "ix_broadcasts_title_trgm",
        "ix_recurrences_due",
        "ix_button_responses_broadcast_created",
        "ix_broadcast_buttons_broadcast_order",
        "ix_delivery_plan_broadcast_order",
        "ix_broadcast_log_broadcast_status_sent",
        "ix_broadcast_subdivisions_scope",
        "ix_broadcasts_status_created",
        "ix_broadcasts_author_created",
        "ix_broadcasts_kind_created",
        "ix_broadcasts_created_id",
        "ix_employee_roles_role_employee",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
    op.drop_constraint(
        "uq_delivery_plan_recipient",
        "broadcast_delivery_plan",
        schema=SCHEMA,
        type_="unique",
    )
    op.drop_constraint(
        "uq_broadcast_target",
        "broadcast_targets",
        schema=SCHEMA,
        type_="unique",
    )
