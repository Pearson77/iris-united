"""Отметка «в переписке ждут администратора».

Команда `/admin-help` зовёт администратора в диалог: он получает личное сообщение
со ссылкой, а сама переписка помечается красным в списке на сайте. Метка — время
вызова, а не счётчик: звали один раз или пять, состояние переписки одно. NULL —
никто не звал; отметка гаснет, когда переписку прочитали или ответили в неё.

Revision ID: 20260822_dialog_admin_help
Revises: 20260818_dialog_counterpart_role
Create Date: 2026-08-22

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20260822_dialog_admin_help"
down_revision = "20260818_dialog_counterpart_role"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.add_column(
        "dialogs",
        sa.Column("admin_help_requested_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    # Частичный индекс: непрочитанных вызовов единицы, а спрашивают о них на каждой
    # загрузке списка — полный индекс по колонке из одних NULL был бы бесполезен.
    op.create_index(
        "ix_dialogs_admin_help",
        "dialogs",
        ["admin_help_requested_at"],
        schema=SCHEMA,
        postgresql_where=sa.text("admin_help_requested_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_dialogs_admin_help", table_name="dialogs", schema=SCHEMA)
    op.drop_column("dialogs", "admin_help_requested_at", schema=SCHEMA)
