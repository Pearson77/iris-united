"""Normalize snapshot timestamps and add query indexes."""

from __future__ import annotations

import os
import re

from alembic import op

revision = "0001_stats_query_indexes"
down_revision = None
branch_labels = None
depends_on = None


def _schema() -> str:
    value = os.environ.get("STATS_DB_SCHEMA", "stats")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError("STATS_DB_SCHEMA must be a PostgreSQL identifier")
    return value


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    schema = _schema()
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".direction_sources (
            id TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL
        )
        """
    )
    for table in ("snapshots", "paid_snapshots"):
        op.execute(
            f"""
            CREATE TABLE IF NOT EXISTS "{schema}"."{table}" (
                id BIGSERIAL PRIMARY KEY,
                direction_source_id TEXT NOT NULL,
                snapshot_date DATE NOT NULL,
                captured_at TIMESTAMPTZ NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )
        op.execute(
            f"""
            ALTER TABLE "{schema}"."{table}"
              ALTER COLUMN snapshot_date TYPE DATE USING snapshot_date::date,
              ALTER COLUMN captured_at TYPE TIMESTAMPTZ USING captured_at::timestamptz
            """
        )
        op.create_index(
            f"ix_{table}_source_date_capture",
            table,
            ["direction_source_id", "snapshot_date", "captured_at", "id"],
            schema=schema,
        )
        op.create_index(
            f"ix_{table}_date_capture",
            table,
            ["snapshot_date", "captured_at", "id"],
            schema=schema,
        )
        op.execute(
            f'ALTER TABLE "{schema}"."{table}" SET '
            "(autovacuum_vacuum_scale_factor = 0.05, "
            "autovacuum_analyze_scale_factor = 0.02)"
        )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".historical_baselines (
            id BIGSERIAL PRIMARY KEY,
            year INTEGER,
            snapshot_date DATE,
            admission_type TEXT,
            direction_name TEXT,
            direction_source_id TEXT,
            metric_key TEXT,
            metric_value DOUBLE PRECISION,
            payload_json TEXT NOT NULL
        )
        """
    )
    for column, sql_type in (
        ("year", "INTEGER"),
        ("snapshot_date", "DATE"),
        ("admission_type", "TEXT"),
        ("direction_name", "TEXT"),
        ("direction_source_id", "TEXT"),
        ("metric_key", "TEXT"),
        ("metric_value", "DOUBLE PRECISION"),
    ):
        op.execute(
            f'ALTER TABLE "{schema}".historical_baselines '
            f'ADD COLUMN IF NOT EXISTS {column} {sql_type}'
        )
    op.execute(
        f"""
        UPDATE "{schema}".historical_baselines
        SET year = COALESCE(year, NULLIF(payload_json::jsonb->>'year', '')::integer),
            snapshot_date = COALESCE(
                snapshot_date, NULLIF(payload_json::jsonb->>'snapshot_date', '')::date
            ),
            admission_type = COALESCE(
                admission_type, NULLIF(payload_json::jsonb->>'admission_type', ''), 'budget'
            ),
            direction_name = COALESCE(
                direction_name, payload_json::jsonb->>'direction_name'
            ),
            direction_source_id = COALESCE(
                direction_source_id, payload_json::jsonb->>'direction_source_id'
            ),
            metric_key = COALESCE(metric_key, payload_json::jsonb->>'metric_key'),
            metric_value = COALESCE(
                metric_value, NULLIF(payload_json::jsonb->>'metric_value', '')::double precision
            )
        """
    )
    op.create_index(
        "ix_historical_baselines_day",
        "historical_baselines",
        ["year", "admission_type", "snapshot_date", "direction_name", "metric_key"],
        schema=schema,
    )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".action_logs (
            id BIGSERIAL PRIMARY KEY,
            payload_json TEXT NOT NULL
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".exports (
            id BIGSERIAL PRIMARY KEY,
            payload_json TEXT NOT NULL
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".site_updates (
            id BIGSERIAL PRIMARY KEY,
            detected_at TEXT NOT NULL,
            state_key TEXT,
            payload_json TEXT NOT NULL
        )
        """
    )
    op.execute(
        f"""
        CREATE UNIQUE INDEX IF NOT EXISTS ux_site_updates_state_key
        ON "{schema}".site_updates (state_key)
        WHERE state_key IS NOT NULL
        """
    )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".bot_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            payload_json TEXT NOT NULL
        )
        """
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    schema = _schema()
    op.drop_index(
        "ix_historical_baselines_day",
        table_name="historical_baselines",
        schema=schema,
    )
    for table in ("paid_snapshots", "snapshots"):
        op.execute(
            f'ALTER TABLE "{schema}"."{table}" RESET '
            "(autovacuum_vacuum_scale_factor, autovacuum_analyze_scale_factor)"
        )
        op.drop_index(f"ix_{table}_date_capture", table_name=table, schema=schema)
        op.drop_index(
            f"ix_{table}_source_date_capture", table_name=table, schema=schema
        )
