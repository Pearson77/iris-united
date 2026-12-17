"""Rename the obsolete system-log permission to bot-hook access."""

from alembic import op
import sqlalchemy as sa

revision = "0014_bot_hooks_permission"
down_revision = "0013_profile_ui_scheme"
branch_labels = None
depends_on = None

SCHEMA = "users"
OLD_CODE = "audit.system_logs.view.global"
NEW_CODE = "audit.bot_hooks.view.global"


def _permission_id(connection: sa.Connection, code: str) -> int | None:
    return connection.execute(
        sa.text(
            f"SELECT id FROM {SCHEMA}.permissions WHERE code = :code"
        ),
        {"code": code},
    ).scalar_one_or_none()


def _rename_or_merge_permission(
    connection: sa.Connection,
    *,
    old_code: str,
    new_code: str,
    description: str,
) -> None:
    """Идемпотентно переименовывает permission, сохраняя связи ролей.

    В production новый код мог быть добавлен seed-механизмом до выполнения
    миграции. Простой UPDATE тогда падает на unique constraint и оставляет
    users-service в restart loop. Если существуют обе строки, переносим связи
    на новую и удаляем только устаревшую строку.
    """
    old_id = _permission_id(connection, old_code)
    new_id = _permission_id(connection, new_code)

    if old_id is not None and new_id is not None and old_id != new_id:
        connection.execute(
            sa.text(
                f"""
                INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id)
                SELECT role_id, :new_id
                FROM {SCHEMA}.role_permissions
                WHERE permission_id = :old_id
                ON CONFLICT (role_id, permission_id) DO NOTHING
                """
            ),
            {"old_id": old_id, "new_id": new_id},
        )
        connection.execute(
            sa.text(
                f"DELETE FROM {SCHEMA}.role_permissions "
                "WHERE permission_id = :old_id"
            ),
            {"old_id": old_id},
        )
        connection.execute(
            sa.text(f"DELETE FROM {SCHEMA}.permissions WHERE id = :old_id"),
            {"old_id": old_id},
        )
    elif old_id is not None and new_id is None:
        connection.execute(
            sa.text(
                f"UPDATE {SCHEMA}.permissions "
                "SET code = :new_code, description = :description "
                "WHERE id = :old_id"
            ),
            {
                "old_id": old_id,
                "new_code": new_code,
                "description": description,
            },
        )
        return
    elif old_id is None and new_id is None:
        connection.execute(
            sa.text(
                f"INSERT INTO {SCHEMA}.permissions (code, description) "
                "VALUES (:new_code, :description)"
            ),
            {"new_code": new_code, "description": description},
        )
        return

    connection.execute(
        sa.text(
            f"UPDATE {SCHEMA}.permissions "
            "SET description = :description WHERE code = :new_code"
        ),
        {"new_code": new_code, "description": description},
    )


def upgrade() -> None:
    _rename_or_merge_permission(
        op.get_bind(),
        old_code=OLD_CODE,
        new_code=NEW_CODE,
        description="Просмотр хуков ботов",
    )


def downgrade() -> None:
    _rename_or_merge_permission(
        op.get_bind(),
        old_code=NEW_CODE,
        new_code=OLD_CODE,
        description="Просмотр системных логов",
    )
