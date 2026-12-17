"""Выдаёт роли права на переписку с ботом (dialogs.*).

`RoleRepository.ensure_seed` доливает новые строки в каталог permissions, но
намеренно не трогает роли, у которых связи уже настроены: иначе оно затирало бы
ручную правку прав. Поэтому новые коды встроенным ролям выдаёт миграция.
"""

from alembic import op
import sqlalchemy as sa

revision = "0018_dialog_permissions"
down_revision = "0017_profile_student_fields"
branch_labels = None
depends_on = None

SCHEMA = "users"

# code -> описание из каталога прав.
PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("dialogs.view.curated", "Просмотр переписки со студентами курируемых групп"),
    ("dialogs.write.curated", "Ответы в переписке со студентами курируемых групп"),
    ("dialogs.view.unit", "Просмотр переписки с людьми своих подразделений"),
    ("dialogs.write.unit", "Ответы в переписке с людьми своих подразделений"),
    ("dialogs.view.global", "Просмотр всей переписки с ботом"),
    ("dialogs.write.global", "Ответы в любой переписке с ботом"),
)

# Выдаётся только «широкий» код: остальные раскрывает closure() по implies.
ROLE_GRANTS: tuple[tuple[str, str], ...] = (
    ("curator", "dialogs.write.curated"),
    ("deputy_department_head", "dialogs.write.unit"),
    ("department_head", "dialogs.write.unit"),
    ("academic_office", "dialogs.write.global"),
    ("deputy_director", "dialogs.write.global"),
    ("director", "dialogs.write.global"),
)


def upgrade() -> None:
    connection = op.get_bind()
    for code, description in PERMISSIONS:
        connection.execute(
            sa.text(
                f"""
                INSERT INTO {SCHEMA}.permissions (code, description)
                VALUES (:code, :description)
                ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description
                """
            ),
            {"code": code, "description": description},
        )

    for role_code, permission_code in ROLE_GRANTS:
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
            {"role_code": role_code, "permission_code": permission_code},
        )


def downgrade() -> None:
    connection = op.get_bind()
    codes = [code for code, _ in PERMISSIONS]
    connection.execute(
        sa.text(
            f"""
            DELETE FROM {SCHEMA}.role_permissions
            WHERE permission_id IN (
                SELECT id FROM {SCHEMA}.permissions WHERE code = ANY(:codes)
            )
            """
        ),
        {"codes": codes},
    )
    connection.execute(
        sa.text(f"DELETE FROM {SCHEMA}.permissions WHERE code = ANY(:codes)"),
        {"codes": codes},
    )
