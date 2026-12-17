"""Расширяет адрес получателя в журнале рассылок до BIGINT.

Revision ID: 20260829_log_target_bigint
Revises: 20260828_dialog_identity
Create Date: 2026-08-29
"""

import sqlalchemy as sa

from alembic import op

revision = "20260829_log_target_bigint"
down_revision = "20260828_dialog_identity"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.alter_column(
        "broadcast_log",
        "target_id",
        existing_type=sa.Integer(),
        type_=sa.BigInteger(),
        existing_nullable=True,
        schema=SCHEMA,
        postgresql_using="target_id::bigint",
    )


def downgrade() -> None:
    op.alter_column(
        "broadcast_log",
        "target_id",
        existing_type=sa.BigInteger(),
        type_=sa.Integer(),
        existing_nullable=True,
        schema=SCHEMA,
        postgresql_using="target_id::integer",
    )
