"""Заводит домен «Наука» и выдаёт его права встроенным ролям.

Как и с «Инициативным студентом» (`0035_proactive_permissions`), одного
дописывания кодов в `ROLE_DEFAULT_PERMISSIONS` на живой базе мало: роли с
настроенными связями сидинг не трогает. Свои статьи ведёт любой сотрудник;
руководство кафедр и лабораторий и куратор видят статьи своего подразделения,
дирекция и учебный отдел -- всего института.

Пользовательские роли (заведённые через редактор ролей) миграция не трогает:
их коды на каждой установке свои. Им права «Науки» выдаются тем же редактором.
"""

from alembic import op
import sqlalchemy as sa

revision = "0038_science_permissions"
down_revision = "0037_mailing_catalog"
branch_labels = None
depends_on = None

SCHEMA = "users"

MANAGE_OWN = "science.publications.manage.own"
VIEW_UNIT = "science.publications.view.unit"
MANAGE_UNIT = "science.publications.manage.unit"
VIEW_GLOBAL = "science.publications.view.global"
MANAGE_GLOBAL = "science.publications.manage.global"

# code -> описание из каталога прав (src/permissions/catalog.py).
PERMISSIONS: tuple[tuple[str, str], ...] = (
    (MANAGE_OWN, "Свои научные статьи: добавление и подтверждение найденных"),
    (VIEW_UNIT, "Просмотр статей и найденных статей сотрудников своих подразделений"),
    (
        MANAGE_UNIT,
        "Подтверждение статей за сотрудников своих подразделений и запуск поиска",
    ),
    (VIEW_GLOBAL, "Просмотр всех статей и найденных статей института"),
    (MANAGE_GLOBAL, "Подтверждение любых статей института и запуск поиска"),
)

# role code -> выдаваемые права; то же, что `_SCIENCE_ADDITION` в roles.py.
ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "employee": (MANAGE_OWN,),
    "teacher": (MANAGE_OWN,),
    "engineer": (MANAGE_OWN,),
    "laboratory_assistant": (MANAGE_OWN,),
    "curator": (MANAGE_UNIT,),
    "deputy_department_head": (MANAGE_UNIT,),
    "department_head": (MANAGE_UNIT,),
    "deputy_laboratory_head": (MANAGE_UNIT,),
    "laboratory_head": (MANAGE_UNIT,),
    "academic_office": (MANAGE_GLOBAL,),
    "academic_office_head": (MANAGE_GLOBAL,),
    "deputy_director": (MANAGE_GLOBAL,),
    "director": (MANAGE_GLOBAL,),
}


def upgrade() -> None:
    connection = op.get_bind()
    for code, description in PERMISSIONS:
        connection.execute(
            sa.text(
                f"""
                INSERT INTO {SCHEMA}.permissions (code, description)
                VALUES (CAST(:code AS VARCHAR), CAST(:description AS VARCHAR))
                ON CONFLICT (code) DO UPDATE SET description = EXCLUDED.description
                """
            ),
            {"code": code, "description": description},
        )

    for role_code, permission_codes in ROLE_GRANTS.items():
        for permission_code in permission_codes:
            connection.execute(
                sa.text(
                    f"""
                    INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id)
                    SELECT r.id, p.id
                    FROM {SCHEMA}.roles AS r, {SCHEMA}.permissions AS p
                    WHERE r.code = CAST(:role_code AS VARCHAR)
                      AND p.code = CAST(:permission_code AS VARCHAR)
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
