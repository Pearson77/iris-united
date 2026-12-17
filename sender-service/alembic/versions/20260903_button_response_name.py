"""Snapshot the clicker's name on broadcast button responses.

Журнал нажатий хранил только `employee_id` и `recipient_profile_id`, а ФИО
собирал заново при каждом открытии карточки рассылки: локальная таблица
`employees` -> план доставки -> живой запрос в users-service. У нажавшего может
не быть строки в `employees` (он пришёл из users-service), плана может не быть
(кнопку нажали в беседе или план пересчитали), а запрос в users-service гасится
при любом сбое связи — и тогда весь столбец «Сотрудник» разом превращался в
«Профиль #123». Имя нажавшего известно в момент нажатия, поэтому оно
записывается снимком, как `recipient_name` у плана доставки.

Существующие строки заполняются тем же снимком из плана доставки и из
`employees` — тем, что до сих пор подставлял read-путь.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20260903_button_response_name"
down_revision = "20260830_row_number"
branch_labels = None
depends_on = None

SCHEMA = "sender"
TABLE = "broadcast_button_responses"


def _has_column(inspector: sa.Inspector, table: str, column: str) -> bool:
    return any(
        item["name"] == column for item in inspector.get_columns(table, schema=SCHEMA)
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # Схему сверяем с живой базой: история этой базы уже теряла файл миграции
    # (см. `20260826_duplicate_rows`), а падение `migrate` останавливает выкат
    # sender-service целиком.
    inspector = sa.inspect(bind)
    if not _has_column(inspector, TABLE, "recipient_name"):
        op.add_column(
            TABLE,
            sa.Column(
                "recipient_name",
                sa.String(length=255),
                nullable=False,
                server_default="",
            ),
            schema=SCHEMA,
        )

    # Backfill из плана доставки: он же был первым источником имени на чтении.
    # `DISTINCT ON` -- у рассылки с повторами Excel-импорта на профиль приходится
    # несколько строк плана, и ФИО в них одно и то же.
    op.execute(
        f"""
        UPDATE {SCHEMA}.{TABLE} AS target
        SET recipient_name = plan.recipient_name
        FROM (
            SELECT DISTINCT ON (broadcast_id, recipient_profile_id)
                   broadcast_id, recipient_profile_id, recipient_name
            FROM {SCHEMA}.broadcast_delivery_plan
            WHERE recipient_profile_id IS NOT NULL
              AND COALESCE(recipient_name, '') <> ''
            ORDER BY broadcast_id, recipient_profile_id, id
        ) AS plan
        WHERE COALESCE(target.recipient_name, '') = ''
          AND target.recipient_profile_id IS NOT NULL
          AND plan.broadcast_id = target.broadcast_id
          AND plan.recipient_profile_id = target.recipient_profile_id
        """
    )
    op.execute(
        f"""
        UPDATE {SCHEMA}.{TABLE} AS target
        SET recipient_name = employee.full_name
        FROM {SCHEMA}.employees AS employee
        WHERE COALESCE(target.recipient_name, '') = ''
          AND target.employee_id IS NOT NULL
          AND employee.id = target.employee_id
          AND COALESCE(employee.full_name, '') <> ''
        """
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_column(TABLE, "recipient_name", schema=SCHEMA)
