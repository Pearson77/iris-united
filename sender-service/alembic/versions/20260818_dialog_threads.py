"""Диалог как переписка, а не как рассылка на одного человека

Раньше «диалог» был записью `broadcasts` с `kind='dialog'`: односторонняя отправка
через тот же план доставки, что и массовая рассылка. Обратной стороны не было вовсе --
входящие сообщения нигде не сохранялись. Теперь переписка живёт своими таблицами:
`dialogs` -- тред с человеком, `dialog_messages` -- лента в обе стороны.

Тред заводится на человека, а не на аккаунт мессенджера: так же адресуется рассылка.
Принадлежность собеседника (группа, подразделения) хранится снимком -- sender-service
не может присоединить таблицы users-service, а фильтровать список по правам нужно в
SQL до limit/offset.

Отправленные личные сообщения переносятся в ленту, а черновики и запланированные
становятся обычными рассылками на одного человека: раздела, где их можно было бы
дооформить как диалог, больше нет.

Revision ID: 20260818_dialog_threads
Revises: 20260812_sender_query_indexes
Create Date: 2026-08-18

"""

from alembic import op
import sqlalchemy as sa

revision = "20260818_dialog_threads"
down_revision = "20260812_sender_query_indexes"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.create_table(
        "dialogs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dialog_key", sa.String(length=64), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column(
            "counterpart_kind",
            sa.String(length=20),
            nullable=False,
            server_default="unknown",
        ),
        sa.Column(
            "counterpart_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("study_group_id", sa.Integer(), nullable=True),
        sa.Column(
            "study_group_title",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column("scope_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("max_user_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "last_channel", sa.String(length=20), nullable=False, server_default=""
        ),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_message_preview",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "last_direction", sa.String(length=3), nullable=False, server_default=""
        ),
        sa.Column("unread_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_read_by_profile_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dialog_key"),
        schema=SCHEMA,
    )
    op.create_index("ix_dialogs_profile_id", "dialogs", ["profile_id"], schema=SCHEMA)
    op.create_index(
        "ix_dialogs_study_group_id", "dialogs", ["study_group_id"], schema=SCHEMA
    )
    op.create_index("ix_dialogs_max_user_id", "dialogs", ["max_user_id"], schema=SCHEMA)
    op.create_index(
        "ix_dialogs_telegram_user_id", "dialogs", ["telegram_user_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_dialogs_last_message", "dialogs", ["last_message_at", "id"], schema=SCHEMA
    )
    op.create_index(
        "ix_dialogs_group_last_message",
        "dialogs",
        ["study_group_id", "last_message_at"],
        schema=SCHEMA,
    )

    op.create_table(
        "dialog_subdivisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dialog_id", sa.Integer(), nullable=False),
        sa.Column("subdivision_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dialog_id"], [f"{SCHEMA}.dialogs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dialog_id", "subdivision_id", name="uq_dialog_subdivision"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dialog_subdivisions_subdivision",
        "dialog_subdivisions",
        ["subdivision_id", "dialog_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "dialog_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dialog_id", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=3), nullable=False),
        sa.Column(
            "kind", sa.String(length=20), nullable=False, server_default="personal"
        ),
        sa.Column(
            "channel", sa.String(length=20), nullable=False, server_default="max"
        ),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("attachments", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("author_profile_id", sa.Integer(), nullable=True),
        sa.Column(
            "author_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("broadcast_id", sa.Integer(), nullable=True),
        sa.Column("external_message_id", sa.String(length=64), nullable=True),
        sa.Column("external_key", sa.String(length=128), nullable=True),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="sent"
        ),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["dialog_id"], [f"{SCHEMA}.dialogs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["broadcast_id"], [f"{SCHEMA}.broadcasts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("external_key"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dialog_messages_dialog_created",
        "dialog_messages",
        ["dialog_id", "created_at", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dialog_messages_author",
        "dialog_messages",
        ["author_profile_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_dialog_messages_broadcast",
        "dialog_messages",
        ["broadcast_id"],
        schema=SCHEMA,
    )

    _migrate_sent_dialogs(op.get_bind())


_INSERT_DIALOGS = """
INSERT INTO {schema}.dialogs (
    dialog_key, profile_id, counterpart_kind, counterpart_name,
    max_user_id, telegram_user_id, last_channel,
    last_message_at, last_message_preview, last_direction,
    unread_count, created_at, updated_at
)
SELECT
    'profile:' || p.recipient_profile_id,
    p.recipient_profile_id,
    'unknown',
    COALESCE(MAX(p.recipient_name), ''),
    MAX(p.recipient_max_user_id),
    MAX(p.recipient_telegram_user_id),
    '',
    MAX(COALESCE(p.sent_at, b.sent_at, b.created_at)),
    LEFT(COALESCE(MAX(b.content), ''), 255),
    'out',
    0,
    MIN(b.created_at),
    MAX(COALESCE(p.sent_at, b.sent_at, b.created_at))
FROM {schema}.broadcast_delivery_plan AS p
JOIN {schema}.broadcasts AS b ON b.id = p.broadcast_id
WHERE b.kind = 'dialog'
  AND b.status IN ('sent', 'partial_failed')
  AND p.recipient_type = 'person'
  AND p.recipient_profile_id IS NOT NULL
GROUP BY p.recipient_profile_id
ON CONFLICT (dialog_key) DO NOTHING
"""

_INSERT_MESSAGES = """
INSERT INTO {schema}.dialog_messages (
    dialog_id, direction, kind, channel, text, attachments,
    author_profile_id, author_name, broadcast_id,
    external_message_id, external_key, status, error, created_at
)
SELECT
    d.id,
    'out',
    'personal',
    CASE
        WHEN p.recipient_max_user_id IS NULL
             AND p.recipient_telegram_user_id IS NOT NULL THEN 'telegram'
        ELSE 'max'
    END,
    b.content,
    '[]',
    b.created_by_id,
    b.created_by,
    b.id,
    COALESCE(p.max_message_id, p.telegram_message_id),
    'bcast:' || b.id || ':' || p.id,
    CASE WHEN p.status = 'sent' THEN 'sent' ELSE 'failed' END,
    COALESCE(p.error, ''),
    COALESCE(p.sent_at, b.sent_at, b.created_at)
FROM {schema}.broadcast_delivery_plan AS p
JOIN {schema}.broadcasts AS b ON b.id = p.broadcast_id
JOIN {schema}.dialogs AS d
  ON d.dialog_key = 'profile:' || p.recipient_profile_id
WHERE b.kind = 'dialog'
  AND b.status IN ('sent', 'partial_failed')
  AND p.recipient_type = 'person'
  AND p.recipient_profile_id IS NOT NULL
ON CONFLICT (external_key) DO NOTHING
"""

# Черновики и запланированные личные сообщения остаются обычными рассылками:
# интерфейса, где их можно дооформить как диалог, больше нет.
_DEMOTE_UNSENT = """
UPDATE {schema}.broadcasts
SET kind = 'broadcast'
WHERE kind = 'dialog'
  AND status NOT IN ('sent', 'partial_failed')
"""


def _migrate_sent_dialogs(connection: sa.Connection) -> None:
    """Переносит отправленные личные сообщения в ленту, остальные -- в рассылки.

    Снимок принадлежности (`study_group_id`, `dialog_subdivisions`) здесь не
    заполняется: его подтянет синхронизация после старта сервиса, у которой есть
    доступ к users-service.
    """
    for statement in (_INSERT_DIALOGS, _INSERT_MESSAGES, _DEMOTE_UNSENT):
        connection.execute(sa.text(statement.format(schema=SCHEMA)))


def downgrade() -> None:
    op.drop_index(
        "ix_dialog_messages_broadcast", table_name="dialog_messages", schema=SCHEMA
    )
    op.drop_index(
        "ix_dialog_messages_author", table_name="dialog_messages", schema=SCHEMA
    )
    op.drop_index(
        "ix_dialog_messages_dialog_created",
        table_name="dialog_messages",
        schema=SCHEMA,
    )
    op.drop_table("dialog_messages", schema=SCHEMA)
    op.drop_index(
        "ix_dialog_subdivisions_subdivision",
        table_name="dialog_subdivisions",
        schema=SCHEMA,
    )
    op.drop_table("dialog_subdivisions", schema=SCHEMA)
    for name in (
        "ix_dialogs_group_last_message",
        "ix_dialogs_last_message",
        "ix_dialogs_telegram_user_id",
        "ix_dialogs_max_user_id",
        "ix_dialogs_study_group_id",
        "ix_dialogs_profile_id",
    ):
        op.drop_index(name, table_name="dialogs", schema=SCHEMA)
    op.drop_table("dialogs", schema=SCHEMA)
