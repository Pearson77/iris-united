"""Добавляет каталог прав с областями self, unit и global.

Миграция сохраняет снимок прежней матрицы, добавляет новые коды и переводит на них
роли. Старые права здесь не удаляются, а system.admin остаётся без изменений.

Revision ID: 0010_permissions_catalog
Revises: 0009_profile_avatar
Create Date: 2026-08-05

"""

from alembic import op
import sqlalchemy as sa

revision = "0010_permissions_catalog"
down_revision = "0009_profile_avatar"
branch_labels = None
depends_on = None

SCHEMA = "users"
SYSTEM_ADMIN = "system.admin"


NEW_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("profiles.avatar.update.self", "Редактирование своего аватара"),
    ("profiles.contacts.update.self", "Редактирование своих контактов"),
    ("accounts.manage.self", "Полное управление своим аккаунтом (пароль, свои сессии)"),
    ("profiles.view.unit", "Просмотр пользователей своих подразделений"),
    (
        "profiles.update.unit",
        "Редактирование профилей пользователей своих подразделений",
    ),
    ("accounts.manage.unit", "Полное управление аккаунтами своих подразделений"),
    (
        "profiles.memberships.manage.unit",
        "Управление принадлежностью к своим подразделениям",
    ),
    ("access.roles.assign.unit", "Назначение ролей пользователям своих подразделений"),
    ("profiles.view.global", "Просмотр всех пользователей"),
    ("profiles.update.global", "Редактирование всех профилей"),
    ("accounts.manage.global", "Полное управление всеми аккаунтами"),
    (
        "profiles.memberships.manage.global",
        "Управление принадлежностью к любым подразделениям",
    ),
    ("access.roles.assign.global", "Назначение ролей любому пользователю"),
    ("structure.subdivisions.view.unit", "Просмотр своих подразделений"),
    (
        "structure.subdivisions.manage.unit",
        "Изменение своих подразделений (без создания и удаления)",
    ),
    ("structure.directions.view.unit", "Просмотр направлений своих подразделений"),
    (
        "structure.directions.manage.unit",
        "Управление направлениями своих подразделений",
    ),
    ("structure.groups.view.unit", "Просмотр учебных групп своих подразделений"),
    (
        "structure.groups.manage.unit",
        "Управление учебными группами своих подразделений",
    ),
    ("structure.subdivisions.view.global", "Просмотр всех подразделений"),
    (
        "structure.subdivisions.manage.global",
        "Управление всеми подразделениями (включая создание и удаление)",
    ),
    ("structure.directions.view.global", "Просмотр всех направлений"),
    ("structure.directions.manage.global", "Управление всеми направлениями"),
    ("structure.groups.view.global", "Просмотр всех учебных групп"),
    ("structure.groups.manage.global", "Управление всеми учебными группами"),
    ("broadcasts.view.own", "Просмотр собственных рассылок"),
    ("broadcasts.manage.own", "Управление собственными рассылками"),
    ("broadcasts.view.unit", "Просмотр рассылок своих подразделений"),
    ("broadcasts.create.curated", "Создание рассылок по курируемым группам"),
    ("broadcasts.create.unit", "Создание рассылок по своим подразделениям"),
    ("broadcasts.manage.unit", "Управление рассылками своих подразделений"),
    ("broadcasts.view.global", "Просмотр всех рассылок"),
    ("broadcasts.create.global", "Создание рассылок по любым аудиториям"),
    ("broadcasts.manage.global", "Управление всеми рассылками"),
    ("chats.view.unit", "Просмотр чатов своих подразделений"),
    ("chats.manage.unit", "Управление чатами своих подразделений"),
    ("chats.view.global", "Просмотр всех чатов"),
    ("chats.manage.global", "Управление всеми чатами"),
    ("admission.view", "Просмотр приёмной кампании и скачивание отчётов"),
    ("admission.data.manage", "Данные и запуск синхронизации приёмной кампании"),
    ("access.roles.view.global", "Просмотр ролей и их прав"),
    ("access.roles.permissions.update.global", "Редактирование прав ролей"),
    ("bots.view.global", "Просмотр раздела «Боты»"),
    ("bots.manage.global", "Управление ботами и ручная отправка отчётов в MAX"),
    ("audit.actions.view.global", "Просмотр журнала действий"),
    ("audit.system_logs.view.global", "Просмотр системных логов"),
    ("integrations.manage.global", "Управление интеграциями и источниками данных"),
    ("files.manage.global", "Управление файловым хранилищем"),
    ("system.settings.manage.global", "Управление настройками системы"),
)


LEGACY_TO_NEW: dict[str, tuple[str, ...]] = {
    "bot.interact": (),
    "stats.curated.view": (),
    "stats.admission.view": ("admission.view",),
    "stats.view_all": ("admission.data.manage", "admission.view"),
    "broadcast.group.send": (
        "broadcasts.create.curated",
        "broadcasts.manage.own",
        "broadcasts.view.own",
    ),
    "broadcast.department.send": (
        "broadcasts.create.unit",
        "broadcasts.view.unit",
        "broadcasts.manage.own",
        "broadcasts.view.own",
    ),
    "broadcast.institute.send": (
        "broadcasts.create.global",
        "broadcasts.view.global",
        "broadcasts.manage.own",
        "broadcasts.view.own",
    ),
    "profiles.view_all": ("profiles.view.global",),
    "curators.manage": (
        "profiles.view.unit",
        "profiles.update.unit",
        "accounts.manage.unit",
        "profiles.memberships.manage.unit",
        "access.roles.assign.unit",
        "structure.subdivisions.view.unit",
        "structure.directions.view.unit",
        "structure.groups.view.unit",
        "structure.groups.manage.unit",
        "chats.view.unit",
        "chats.manage.unit",
    ),
    "users.manage": (
        "profiles.view.global",
        "profiles.update.global",
        "accounts.manage.global",
        "profiles.memberships.manage.global",
        "access.roles.assign.global",
        "access.roles.view.global",
    ),
    "structure.manage": (
        "structure.subdivisions.view.global",
        "structure.subdivisions.manage.global",
        "structure.directions.view.global",
        "structure.directions.manage.global",
        "structure.groups.view.global",
        "structure.groups.manage.global",
    ),
    "logs.view": ("audit.actions.view.global",),
    "logs.view_all": ("audit.actions.view.global", "audit.system_logs.view.global"),
    "files.manage": ("files.manage.global",),
}


SELF_BLOCK: tuple[str, ...] = (
    "accounts.manage.self",
    "profiles.avatar.update.self",
    "profiles.contacts.update.self",
)


def upgrade() -> None:
    connection = op.get_bind()

    op.create_table(
        "role_permission_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("role_code", sa.String(64), nullable=False, index=True),
        sa.Column("permission_code", sa.String(64), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "role_code", "permission_code", name="uq_role_permission_snapshot"
        ),
        schema=SCHEMA,
    )

    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.role_permission_snapshots (role_code, permission_code)
            SELECT r.code, p.code
            FROM {SCHEMA}.role_permissions rp
            JOIN {SCHEMA}.roles r ON r.id = rp.role_id
            JOIN {SCHEMA}.permissions p ON p.id = rp.permission_id
            ON CONFLICT DO NOTHING
            """
        )
    )

    for code, description in NEW_PERMISSIONS:
        connection.execute(
            sa.text(
                f"INSERT INTO {SCHEMA}.permissions (code, description) VALUES (:code, :description) "
                "ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description"
            ),
            {"code": code, "description": description},
        )

    permission_ids = {
        row[1]: row[0]
        for row in connection.execute(
            sa.text(f"SELECT id, code FROM {SCHEMA}.permissions")
        ).all()
    }
    roles = connection.execute(sa.text(f"SELECT id, code FROM {SCHEMA}.roles")).all()

    for role_id, _role_code in roles:
        current = {
            row[0]
            for row in connection.execute(
                sa.text(
                    f"SELECT p.code FROM {SCHEMA}.role_permissions rp "
                    f"JOIN {SCHEMA}.permissions p ON p.id = rp.permission_id "
                    "WHERE rp.role_id = :role_id"
                ),
                {"role_id": role_id},
            ).all()
        }
        if SYSTEM_ADMIN in current:
            continue
        translated: set[str] = set(SELF_BLOCK)
        for code in current:
            translated.update(LEGACY_TO_NEW.get(code, ()))
        for code in sorted(translated - current):
            permission_id = permission_ids.get(code)
            if permission_id is None:
                continue
            connection.execute(
                sa.text(
                    f"INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id) "
                    "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
                ),
                {"role_id": role_id, "permission_id": permission_id},
            )


def downgrade() -> None:
    connection = op.get_bind()

    snapshot = connection.execute(
        sa.text(
            f"SELECT role_code, permission_code FROM {SCHEMA}.role_permission_snapshots"
        )
    ).all()
    if snapshot:
        role_ids = {
            row[1]: row[0]
            for row in connection.execute(
                sa.text(f"SELECT id, code FROM {SCHEMA}.roles")
            ).all()
        }
        permission_ids = {
            row[1]: row[0]
            for row in connection.execute(
                sa.text(f"SELECT id, code FROM {SCHEMA}.permissions")
            ).all()
        }
        connection.execute(sa.text(f"DELETE FROM {SCHEMA}.role_permissions"))
        for role_code, permission_code in snapshot:
            role_id = role_ids.get(role_code)
            permission_id = permission_ids.get(permission_code)
            if role_id is None or permission_id is None:
                continue
            connection.execute(
                sa.text(
                    f"INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id) "
                    "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
                ),
                {"role_id": role_id, "permission_id": permission_id},
            )

    codes = [code for code, _ in NEW_PERMISSIONS]
    connection.execute(
        sa.text(f"DELETE FROM {SCHEMA}.permissions WHERE code = ANY(:codes)"),
        {"codes": codes},
    )
    op.drop_table("role_permission_snapshots", schema=SCHEMA)
