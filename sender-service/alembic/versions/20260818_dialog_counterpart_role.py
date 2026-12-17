"""Роль собеседника в снимке диалога

В списке переписок под именем показывалась не роль, а вид собеседника
(«сотрудник»/«студент») -- у сотрудников это ничего не говорило о человеке.
Роль приходит вместе с остальным снимком принадлежности из users-service:
код нужен логике, готовое название -- показу, потому что кастомные роли
заводятся в users-service и словаря по коду здесь нет.

Колонки пустые: их заполнит обычная досинхронизация снимков
(`DialogService.refresh_stale_scopes`), которая и так гоняется при старте.

Revision ID: 20260818_dialog_counterpart_role
Revises: 20260818_dialog_threads
Create Date: 2026-08-18

"""

from alembic import op
import sqlalchemy as sa

revision = "20260818_dialog_counterpart_role"
down_revision = "20260818_dialog_threads"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.add_column(
        "dialogs",
        sa.Column(
            "counterpart_role", sa.String(length=64), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "dialogs",
        sa.Column(
            "counterpart_role_name",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        schema=SCHEMA,
    )
    # Снимок считается устаревшим -- досинхронизация подтянет роли вместе с
    # группой и подразделениями, отдельного прохода по базе не нужно.
    op.execute(f"UPDATE {SCHEMA}.dialogs SET scope_synced_at = NULL")


def downgrade() -> None:
    op.drop_column("dialogs", "counterpart_role_name", schema=SCHEMA)
    op.drop_column("dialogs", "counterpart_role", schema=SCHEMA)
