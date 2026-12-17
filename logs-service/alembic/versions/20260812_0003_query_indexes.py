"""Optimize log filtering, cursor pagination, and retention scans."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003_query_indexes"
down_revision = "0002_drop_raw_logs"
branch_labels = None
depends_on = None

SCHEMA = "logs"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    indexes = (
        ("ix_action_logs_created_id", "action_logs", [sa.text("created_at DESC"), sa.text("id DESC")]),
        (
            "ix_action_logs_service_created",
            "action_logs",
            ["service", sa.text("created_at DESC"), sa.text("id DESC")],
        ),
        (
            "ix_action_logs_action_created",
            "action_logs",
            ["action", sa.text("created_at DESC"), sa.text("id DESC")],
        ),
        ("ix_webhook_events_received_id", "webhook_events", [sa.text("received_at DESC"), sa.text("id DESC")]),
        (
            "ix_webhook_events_service_received",
            "webhook_events",
            ["service", sa.text("received_at DESC"), sa.text("id DESC")],
        ),
        (
            "ix_webhook_events_type_received",
            "webhook_events",
            ["update_type", sa.text("received_at DESC"), sa.text("id DESC")],
        ),
    )
    for name, table, columns in indexes:
        op.create_index(name, table, columns, schema=SCHEMA)
    op.create_index(
        "ix_webhook_events_invalid_received",
        "webhook_events",
        [sa.text("received_at DESC"), sa.text("id DESC")],
        schema=SCHEMA,
        postgresql_where=sa.text("signature_valid = false"),
    )
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        f"CREATE INDEX ix_action_logs_actor_name_trgm ON {SCHEMA}.action_logs "
        "USING gin (actor_name gin_trgm_ops)"
    )
    op.execute(
        f"CREATE INDEX ix_action_logs_summary_trgm ON {SCHEMA}.action_logs "
        "USING gin (summary gin_trgm_ops)"
    )
    op.execute(
        f"CREATE INDEX ix_webhook_events_text_trgm ON {SCHEMA}.webhook_events "
        "USING gin (text gin_trgm_ops)"
    )
    op.execute(
        f"CREATE INDEX ix_webhook_events_update_key_trgm ON {SCHEMA}.webhook_events "
        "USING gin (update_key gin_trgm_ops)"
    )
    for index_name in (
        "ix_logs_action_logs_created_at",
        "ix_logs_action_logs_service",
        "ix_logs_action_logs_action",
        "ix_logs_webhook_events_received_at",
        "ix_logs_webhook_events_service",
        "ix_logs_webhook_events_update_type",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
    for table in ("action_logs", "webhook_events"):
        op.execute(
            f"ALTER TABLE {SCHEMA}.{table} SET "
            "(autovacuum_vacuum_scale_factor = 0.05, "
            "autovacuum_analyze_scale_factor = 0.02)"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in ("action_logs", "webhook_events"):
        op.execute(
            f"ALTER TABLE {SCHEMA}.{table} RESET "
            "(autovacuum_vacuum_scale_factor, autovacuum_analyze_scale_factor)"
        )
    for index_name in (
        "ix_webhook_events_update_key_trgm",
        "ix_webhook_events_text_trgm",
        "ix_action_logs_summary_trgm",
        "ix_action_logs_actor_name_trgm",
        "ix_webhook_events_invalid_received",
        "ix_webhook_events_type_received",
        "ix_webhook_events_service_received",
        "ix_webhook_events_received_id",
        "ix_action_logs_action_created",
        "ix_action_logs_service_created",
        "ix_action_logs_created_id",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
