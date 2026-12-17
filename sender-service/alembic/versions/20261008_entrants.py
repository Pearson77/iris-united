"""Абитуриенты, запустившие бота по QR-коду со стенда приёмной комиссии.

Стенд показывает ссылки `?start=entrant` на ботов MAX и Telegram. По этому токену
sender-service понимает, что пришёл поступающий, а не студент или сотрудник, и
вместо регистрации по ФИО записывает его аккаунт мессенджера сюда.

Профиля у абитуриента нет, поэтому строка -- аккаунт мессенджера: UNIQUE на паре
(канал, идентификатор) превращает повторный скан в обновление, а не в дубль.

Revision ID: 20261008_entrants
Revises: 20260909_telegram_group_chats
Create Date: 2026-10-08

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20261008_entrants"
down_revision = "20260909_telegram_group_chats"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.create_table(
        "entrants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("messenger_user_id", sa.BigInteger(), nullable=False),
        sa.Column("messenger_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("first_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("last_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("username", sa.String(255), nullable=False, server_default=""),
        sa.Column("start_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "first_started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "channel", "messenger_user_id", name="uq_entrants_messenger"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_entrants_last_started",
        "entrants",
        ["last_started_at", "id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_entrants_last_started", table_name="entrants", schema=SCHEMA)
    op.drop_table("entrants", schema=SCHEMA)
