"""bot-service: webhook_configs (schema `bot`)

Revision ID: e7b1c04a9f52
Revises:
Create Date: 2026-08-08

Идентификатор ревизии намеренно не `0001_bot_initial`: под этим именем в схеме `bot`
уже жила миграция прежнего bot-service, создававшая `bot.webhook_events` (сырые апдейты,
с тех пор уехавшие в logs-service через брокер событий). Повторно занятый id alembic читает как
«я уже на head» и молча не выполняет ничего — таблица не создаётся, а в логах остаются
только две строки про PostgresqlImpl. Отсюда же и `_reset_foreign_alembic_history` в
`src/core/database.py`: чужая запись в `alembic_version_bot` сбрасывается на старте.

Создание таблицы идемпотентно: история этой схемы уже переписывалась, и повторный
прогон ревизии на существующей таблице не должен ронять старт сервиса.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e7b1c04a9f52"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "bot"


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    if sa.inspect(op.get_bind()).has_table("webhook_configs", schema=SCHEMA):
        return

    op.create_table(
        "webhook_configs",
        sa.Column("channel", sa.String(length=20), primary_key=True),
        sa.Column("url", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("secret", sa.String(length=255), nullable=False, server_default=""),
        sa.Column(
            "update_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "last_status", sa.String(length=20), nullable=False, server_default="never"
        ),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_registered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("webhook_configs", schema=SCHEMA)
