"""Заводит роль «Куратор-студент» и право на просмотр курируемых групп.

Куратор-студент — обучающийся, помогающий куратору-преподавателю вести группу.
Связь с группами у него та же (`curator_groups`), но из области `curated` он
получает только просмотр: `structure.groups.view.curated` открывает список своих
групп и их состав, и больше ничего.

`RoleRepository.ensure_seed` завёл бы и роль, и её права сам (роль новая, связей
у неё ещё нет), но тогда они появились бы только при следующем старте сервиса.
Миграция делает это детерминированно — до того, как кого-нибудь назначат
куратором-студентом.
"""

from alembic import op
import sqlalchemy as sa

revision = "0019_student_curator_role"
down_revision = "0018_dialog_permissions"
branch_labels = None
depends_on = None

SCHEMA = "users"

ROLE_CODE = "student_curator"
ROLE_NAME = "Куратор-студент"
ROLE_DESCRIPTION = "Куратор-студент: просмотр своих учебных групп и их состава"
# Порядок отображения: между «Студентом» (10) и «Сотрудником» (20). На проверки
# доступа не влияет — см. `users.roles.level`.
ROLE_LEVEL = 15

PERMISSION_CODE = "structure.groups.view.curated"
PERMISSION_DESCRIPTION = "Просмотр курируемых учебных групп и их состава"

# Права роли: своя учётная запись плюс просмотр курируемых групп. Остальное
# (аватар, контакты) раскрывает closure() по графу implies.
ROLE_GRANTS: tuple[str, ...] = ("accounts.manage.self", PERMISSION_CODE)


def upgrade() -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.permissions (code, description)
            VALUES (:code, :description)
            ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description
            """
        ),
        {"code": PERMISSION_CODE, "description": PERMISSION_DESCRIPTION},
    )
    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.roles (code, name, description, level, is_system)
            VALUES (:code, :name, :description, :level, true)
            ON CONFLICT (code) DO UPDATE
            SET name = EXCLUDED.name,
                description = EXCLUDED.description,
                level = EXCLUDED.level,
                is_system = true
            """
        ),
        {
            "code": ROLE_CODE,
            "name": ROLE_NAME,
            "description": ROLE_DESCRIPTION,
            "level": ROLE_LEVEL,
        },
    )
    for permission_code in ROLE_GRANTS:
        connection.execute(
            sa.text(
                f"""
                INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id)
                SELECT r.id, p.id
                FROM {SCHEMA}.roles AS r, {SCHEMA}.permissions AS p
                WHERE r.code = :role_code AND p.code = :permission_code
                ON CONFLICT (role_id, permission_id) DO NOTHING
                """
            ),
            {"role_code": ROLE_CODE, "permission_code": permission_code},
        )


def downgrade() -> None:
    connection = op.get_bind()
    # Роль удаляется вместе со своими назначениями и связями с правами: у
    # `profile_roles` и `role_permissions` внешние ключи с ON DELETE CASCADE.
    connection.execute(
        sa.text(f"DELETE FROM {SCHEMA}.roles WHERE code = :code"),
        {"code": ROLE_CODE},
    )
    connection.execute(
        sa.text(
            f"""
            DELETE FROM {SCHEMA}.role_permissions
            WHERE permission_id IN (
                SELECT id FROM {SCHEMA}.permissions WHERE code = :code
            )
            """
        ),
        {"code": PERMISSION_CODE},
    )
    connection.execute(
        sa.text(f"DELETE FROM {SCHEMA}.permissions WHERE code = :code"),
        {"code": PERMISSION_CODE},
    )
