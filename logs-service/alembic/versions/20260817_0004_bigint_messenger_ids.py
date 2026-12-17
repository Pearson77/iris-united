"""Widen actor/user id columns to BIGINT for messenger identifiers."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0004_bigint_messenger_ids"
down_revision = "0003_query_indexes"
branch_labels = None
depends_on = None

SCHEMA = "logs"

_COLUMNS = (
    ("action_logs", "actor_id"),
    ("webhook_events", "user_id"),
)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, column in _COLUMNS:
        op.alter_column(
            table,
            column,
            type_=sa.BigInteger(),
            existing_type=sa.Integer(),
            existing_nullable=True,
            schema=SCHEMA,
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, column in _COLUMNS:
        op.execute(
            f"UPDATE {SCHEMA}.{table} SET {column} = NULL "
            f"WHERE {column} > 2147483647 OR {column} < -2147483648"
        )
        op.alter_column(
            table,
            column,
            type_=sa.Integer(),
            existing_type=sa.BigInteger(),
            existing_nullable=True,
            schema=SCHEMA,
        )
