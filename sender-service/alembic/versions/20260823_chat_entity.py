"""Чат как сущность: синхронизация с MAX и привязка к учебной группе.

Раньше `conversations` держала два поля, которые администратор вводил руками, и
ничего не знала о реальной беседе: состоит ли там бот, как она называется сейчас,
сколько в ней людей. Теперь строка — снимок беседы MAX, который поддерживают
вебхуки и периодическая сверка, плюс привязка к учебной группе.

Связь с группой хранится по значению: `users.study_groups` живёт в чужой базе, и
внешнего ключа между сервисами быть не может. UNIQUE на `study_group_id` даёт
«не более одного чата на группу» на уровне БД, а не на уровне ревью.

`is_active` заполняется по `bot_status`: у существующих записей состояние бота
неизвестно, поэтому все они получают `unknown` и остаются неактивными до первой
сверки. Это намеренно: рассылка не должна уйти в беседу, про которую система не
знает даже, есть ли там бот.

`conversation_members` удаляется — на неё нет ни одной ссылки в коде, она осталась
от каталога сотрудников бота.

Revision ID: 20260823_chat_entity
Revises: 20260822_dialog_admin_help
Create Date: 2026-08-23

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20260823_chat_entity"
down_revision = "20260822_dialog_admin_help"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def _chat_columns() -> tuple[sa.Column, ...]:
    """Свежие объекты колонок: одну и ту же Column нельзя добавить дважды."""
    return (
        sa.Column("channel", sa.String(20), nullable=False, server_default="max"),
        sa.Column("title", sa.String(255), nullable=False, server_default=""),
        sa.Column("chat_type", sa.String(20), nullable=False, server_default=""),
        sa.Column("link", sa.String(500), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("owner_user_id", sa.BigInteger(), nullable=True),
        sa.Column("participants_count", sa.Integer(), nullable=True),
        sa.Column(
            "bot_status", sa.String(20), nullable=False, server_default="unknown"
        ),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "sync_status", sa.String(20), nullable=False, server_default="pending"
        ),
        sa.Column("sync_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("study_group_id", sa.Integer(), nullable=True),
        sa.Column(
            "study_group_title", sa.String(255), nullable=False, server_default=""
        ),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def upgrade() -> None:
    for column in _chat_columns():
        op.add_column("conversations", column, schema=SCHEMA)

    op.create_unique_constraint(
        "uq_conversations_study_group",
        "conversations",
        ["study_group_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_conversations_active_group",
        "conversations",
        ["is_active", "study_group_id"],
        schema=SCHEMA,
    )

    op.drop_table("conversation_members", schema=SCHEMA)

    # Адрес беседы отдельно от `recipient_address`: последний остаётся полем для
    # показа, а адресация не должна зависеть от его форматирования.
    op.add_column(
        "broadcast_delivery_plan",
        sa.Column("recipient_chat_id", sa.String(120), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "broadcast_log",
        sa.Column("recipient_chat_id", sa.String(120), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "broadcasts",
        sa.Column(
            "send_to_group_chats",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("broadcasts", "send_to_group_chats", schema=SCHEMA)
    op.drop_column("broadcast_log", "recipient_chat_id", schema=SCHEMA)
    op.drop_column("broadcast_delivery_plan", "recipient_chat_id", schema=SCHEMA)

    op.create_table(
        "conversation_members",
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            [f"{SCHEMA}.conversations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"], [f"{SCHEMA}.employees.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("conversation_id", "employee_id"),
        schema=SCHEMA,
    )

    op.drop_index(
        "ix_conversations_active_group", table_name="conversations", schema=SCHEMA
    )
    op.drop_constraint(
        "uq_conversations_study_group",
        "conversations",
        type_="unique",
        schema=SCHEMA,
    )
    for column in reversed(_chat_columns()):
        op.drop_column("conversations", column.name, schema=SCHEMA)
