"""Отметка «Фундаментальная дисциплина» у мероприятия.

Revision ID: 0002_events_is_fundamental
Revises: 0001_events_initial
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_events_is_fundamental"
down_revision = "0001_events_initial"
branch_labels = None
depends_on = None

SCHEMA = "events"


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column(
            "is_fundamental", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("events", "is_fundamental", schema=SCHEMA)
