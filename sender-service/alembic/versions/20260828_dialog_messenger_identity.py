"""Разделяет профильные треды на переписки конкретных аккаунтов мессенджеров.

Revision ID: 20260828_dialog_identity
Revises: 20260827_registration_requests
Create Date: 2026-08-28
"""

from alembic import op

revision = "20260828_dialog_identity"
down_revision = "20260827_registration_requests"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    # Сначала создаём канонические строки для каждого известного аккаунта. Если
    # анонимный тред с таким ключом уже есть, ниже он получит профильный снимок и
    # сообщения старой профильной строки.
    op.execute(
        f"""
        INSERT INTO {SCHEMA}.dialogs (
            dialog_key, profile_id, counterpart_kind, counterpart_name,
            counterpart_role, counterpart_role_name,
            study_group_id, study_group_title, scope_synced_at,
            max_user_id, telegram_user_id, last_channel,
            last_message_at, last_message_preview, last_direction,
            unread_count, last_read_at, last_read_by_profile_id,
            admin_help_requested_at, created_at, updated_at
        )
        SELECT DISTINCT ON (d.max_user_id)
            'max:' || d.max_user_id, d.profile_id, d.counterpart_kind,
            d.counterpart_name, d.counterpart_role, d.counterpart_role_name,
            d.study_group_id, d.study_group_title, d.scope_synced_at,
            d.max_user_id, NULL, 'max', d.last_message_at,
            d.last_message_preview, d.last_direction, d.unread_count,
            d.last_read_at, d.last_read_by_profile_id,
            d.admin_help_requested_at, d.created_at, d.updated_at
        FROM {SCHEMA}.dialogs d
        WHERE d.dialog_key LIKE 'profile:%' AND d.max_user_id IS NOT NULL
        ORDER BY d.max_user_id, d.updated_at DESC, d.id DESC
        ON CONFLICT (dialog_key) DO UPDATE SET
            profile_id = EXCLUDED.profile_id,
            counterpart_kind = EXCLUDED.counterpart_kind,
            counterpart_name = EXCLUDED.counterpart_name,
            counterpart_role = EXCLUDED.counterpart_role,
            counterpart_role_name = EXCLUDED.counterpart_role_name,
            study_group_id = EXCLUDED.study_group_id,
            study_group_title = EXCLUDED.study_group_title,
            scope_synced_at = EXCLUDED.scope_synced_at,
            max_user_id = EXCLUDED.max_user_id,
            telegram_user_id = NULL,
            last_channel = 'max',
            updated_at = GREATEST({SCHEMA}.dialogs.updated_at, EXCLUDED.updated_at)
        """
    )
    op.execute(
        f"""
        INSERT INTO {SCHEMA}.dialogs (
            dialog_key, profile_id, counterpart_kind, counterpart_name,
            counterpart_role, counterpart_role_name,
            study_group_id, study_group_title, scope_synced_at,
            max_user_id, telegram_user_id, last_channel,
            last_message_at, last_message_preview, last_direction,
            unread_count, last_read_at, last_read_by_profile_id,
            admin_help_requested_at, created_at, updated_at
        )
        SELECT DISTINCT ON (d.telegram_user_id)
            'telegram:' || d.telegram_user_id, d.profile_id, d.counterpart_kind,
            d.counterpart_name, d.counterpart_role, d.counterpart_role_name,
            d.study_group_id, d.study_group_title, d.scope_synced_at,
            NULL, d.telegram_user_id, 'telegram', d.last_message_at,
            d.last_message_preview, d.last_direction, d.unread_count,
            d.last_read_at, d.last_read_by_profile_id,
            d.admin_help_requested_at, d.created_at, d.updated_at
        FROM {SCHEMA}.dialogs d
        WHERE d.dialog_key LIKE 'profile:%' AND d.telegram_user_id IS NOT NULL
        ORDER BY d.telegram_user_id, d.updated_at DESC, d.id DESC
        ON CONFLICT (dialog_key) DO UPDATE SET
            profile_id = EXCLUDED.profile_id,
            counterpart_kind = EXCLUDED.counterpart_kind,
            counterpart_name = EXCLUDED.counterpart_name,
            counterpart_role = EXCLUDED.counterpart_role,
            counterpart_role_name = EXCLUDED.counterpart_role_name,
            study_group_id = EXCLUDED.study_group_id,
            study_group_title = EXCLUDED.study_group_title,
            scope_synced_at = EXCLUDED.scope_synced_at,
            max_user_id = NULL,
            telegram_user_id = EXCLUDED.telegram_user_id,
            last_channel = 'telegram',
            updated_at = GREATEST({SCHEMA}.dialogs.updated_at, EXCLUDED.updated_at)
        """
    )

    # Один профильный тред мог иметь два канала. Каждая строка ленты переезжает в
    # тред своего фактического канала; идентификаторы сообщений сохраняются.
    op.execute(
        f"""
        UPDATE {SCHEMA}.dialog_messages AS m
        SET dialog_id = target.id
        FROM {SCHEMA}.dialogs AS source, {SCHEMA}.dialogs AS target
        WHERE m.dialog_id = source.id
          AND target.dialog_key = CASE
              WHEN m.channel = 'telegram' THEN 'telegram:' || source.telegram_user_id
              ELSE 'max:' || source.max_user_id
          END
          AND source.dialog_key LIKE 'profile:%'
        """
    )
    op.execute(
        f"""
        INSERT INTO {SCHEMA}.dialog_subdivisions (dialog_id, subdivision_id)
        SELECT target.id, link.subdivision_id
        FROM {SCHEMA}.dialogs source
        JOIN {SCHEMA}.dialog_subdivisions link ON link.dialog_id = source.id
        JOIN {SCHEMA}.dialogs target ON target.dialog_key IN (
            CASE WHEN source.max_user_id IS NOT NULL
                 THEN 'max:' || source.max_user_id END,
            CASE WHEN source.telegram_user_id IS NOT NULL
                 THEN 'telegram:' || source.telegram_user_id END
        )
        WHERE source.dialog_key LIKE 'profile:%'
        ON CONFLICT ON CONSTRAINT uq_dialog_subdivision DO NOTHING
        """
    )
    # Пустые треды, созданные старым `/by-profile` без привязанного бота, больше не
    # являются диалогами. Все идентифицируемые сообщения уже перенесены выше.
    op.execute(f"DELETE FROM {SCHEMA}.dialogs WHERE dialog_key LIKE 'profile:%'")

    # Сводка каждой новой строки считается по её собственной ленте, чтобы MAX и
    # Telegram больше не наследовали общее последнее сообщение и общий счётчик.
    op.execute(
        f"""
        UPDATE {SCHEMA}.dialogs AS d
        SET last_message_at = (
                SELECT m.created_at
                FROM {SCHEMA}.dialog_messages m
                WHERE m.dialog_id = d.id
                ORDER BY m.created_at DESC, m.id DESC
                LIMIT 1
            ),
            last_message_preview = LEFT(COALESCE((
                SELECT m.text
                FROM {SCHEMA}.dialog_messages m
                WHERE m.dialog_id = d.id
                ORDER BY m.created_at DESC, m.id DESC
                LIMIT 1
            ), ''), 255),
            last_direction = COALESCE((
                SELECT m.direction
                FROM {SCHEMA}.dialog_messages m
                WHERE m.dialog_id = d.id
                ORDER BY m.created_at DESC, m.id DESC
                LIMIT 1
            ), ''),
            unread_count = (
                SELECT COUNT(*)::integer
                FROM {SCHEMA}.dialog_messages m
                WHERE m.dialog_id = d.id
                  AND m.direction = 'in'
                  AND (d.last_read_at IS NULL OR m.created_at > d.last_read_at)
            ),
            last_channel = CASE
                WHEN d.max_user_id IS NOT NULL THEN 'max' ELSE 'telegram' END
        WHERE d.max_user_id IS NOT NULL OR d.telegram_user_id IS NOT NULL
        """
    )
    op.create_index(
        "uq_dialogs_max_user_id",
        "dialogs",
        ["max_user_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where="max_user_id IS NOT NULL",
    )
    op.create_index(
        "uq_dialogs_telegram_user_id",
        "dialogs",
        ["telegram_user_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where="telegram_user_id IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_dialogs_single_messenger_identity",
        "dialogs",
        "(max_user_id IS NOT NULL AND telegram_user_id IS NULL "
        "AND dialog_key = 'max:' || max_user_id) OR "
        "(max_user_id IS NULL AND telegram_user_id IS NOT NULL "
        "AND dialog_key = 'telegram:' || telegram_user_id)",
        schema=SCHEMA,
    )


def downgrade() -> None:
    # Историю обратно не склеиваем: это потеряло бы однозначность прочтения и
    # вызовов администратора. Откат снимает только новые ограничения схемы.
    op.drop_constraint(
        "ck_dialogs_single_messenger_identity", "dialogs", schema=SCHEMA
    )
    op.drop_index("uq_dialogs_telegram_user_id", table_name="dialogs", schema=SCHEMA)
    op.drop_index("uq_dialogs_max_user_id", table_name="dialogs", schema=SCHEMA)
