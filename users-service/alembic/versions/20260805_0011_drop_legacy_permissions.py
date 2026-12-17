"""Удаляет устаревшие плоские коды разрешений.

Перед удалением проверяет установку нового каталога и наличие активного системного
администратора. Снимок прежней матрицы ролей сохраняется для аудита.

Revision ID: 0011_drop_legacy_permissions
Revises: 0010_permissions_catalog
Create Date: 2026-08-05

"""

from alembic import op
import sqlalchemy as sa

revision = "0011_drop_legacy_permissions"
down_revision = "0010_permissions_catalog"
branch_labels = None
depends_on = None

SCHEMA = "users"


LEGACY_CODES: tuple[str, ...] = (
    "bot.interact",
    "stats.admission.view",
    "stats.curated.view",
    "stats.view_all",
    "broadcast.group.send",
    "broadcast.department.send",
    "broadcast.institute.send",
    "curators.manage",
    "profiles.view_all",
    "users.manage",
    "structure.manage",
    "files.manage",
    "logs.view",
    "logs.view_all",
)


CATALOG_SENTINEL = "admission.view"


def upgrade() -> None:
    connection = op.get_bind()

    installed = connection.execute(
        sa.text(f"SELECT 1 FROM {SCHEMA}.permissions WHERE code = :code"),
        {"code": CATALOG_SENTINEL},
    ).first()
    if installed is None:
        raise RuntimeError(
            "Новый каталог permissions не установлен — сначала выполните 0010_permissions_catalog"
        )

    admins = connection.execute(
        sa.text(
            f"""
            SELECT COUNT(*)
            FROM {SCHEMA}.profiles p
            JOIN {SCHEMA}.profile_roles pr ON pr.profile_id = p.id
            JOIN {SCHEMA}.role_permissions rp ON rp.role_id = pr.role_id
            JOIN {SCHEMA}.permissions perm ON perm.id = rp.permission_id
            JOIN {SCHEMA}.accounts a ON a.profile_id = p.id
            WHERE perm.code = 'system.admin' AND p.is_active AND a.is_active
            """
        )
    ).scalar_one()
    if not admins:
        raise RuntimeError(
            "Нет ни одного активного администратора — удаление старых прав отменено"
        )

    connection.execute(
        sa.text(f"DELETE FROM {SCHEMA}.permissions WHERE code = ANY(:codes)"),
        {"codes": list(LEGACY_CODES)},
    )


def downgrade() -> None:
    connection = op.get_bind()

    descriptions = {
        "bot.interact": "Взаимодействие с ботом (рассылки, кнопки, команды)",
        "stats.admission.view": "Просмотр статистики приёмной комиссии",
        "stats.curated.view": "Просмотр статистики по курируемым группам",
        "stats.view_all": "Просмотр всей статистики института",
        "broadcast.group.send": "Рассылки по своим учебным группам",
        "broadcast.department.send": "Рассылки по студентам кафедры",
        "broadcast.institute.send": "Рассылки по всему институту",
        "curators.manage": "Управление кураторами",
        "profiles.view_all": "Просмотр всех сотрудников института и их профилей",
        "users.manage": "Управление пользователями и ролями",
        "structure.manage": "Управление структурой института (подразделения, направления, группы)",
        "files.manage": "Управление файловым хранилищем (все файлы системы)",
        "logs.view": "Просмотр журнала действий своего сервиса",
        "logs.view_all": "Просмотр всех логов системы",
    }
    for code, description in descriptions.items():
        connection.execute(
            sa.text(
                f"INSERT INTO {SCHEMA}.permissions (code, description) VALUES (:code, :description) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "description": description},
        )

    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id)
            SELECT r.id, p.id
            FROM {SCHEMA}.role_permission_snapshots s
            JOIN {SCHEMA}.roles r ON r.code = s.role_code
            JOIN {SCHEMA}.permissions p ON p.code = s.permission_code
            WHERE s.permission_code = ANY(:codes)
            ON CONFLICT DO NOTHING
            """
        ),
        {"codes": list(descriptions)},
    )
