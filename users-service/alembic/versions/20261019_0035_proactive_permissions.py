"""Заводит домен «Инициативный студент» и выдаёт его права ролям.

Как и с заявками (`0034_requests_permissions`), одного дописывания кодов в
`ROLE_DEFAULT_PERMISSIONS` на живой базе мало: роли с настроенными связями сидинг
не трогает. Свой баланс и рейтинг видят студенты, итоги семестра -- преподаватели
и руководство, проверку достижений, настройку и выдачу призов ведёт дирекция.
"""

from alembic import op
import sqlalchemy as sa

revision = "0035_proactive_permissions"
down_revision = "0034_requests_permissions"
branch_labels = None
depends_on = None

SCHEMA = "users"

VIEW_OWN = "proactive.view.own"
REPORTS_VIEW_GLOBAL = "proactive.reports.view.global"
ACHIEVEMENTS_REVIEW_GLOBAL = "proactive.achievements.review.global"
MANAGE_GLOBAL = "proactive.manage.global"
PRIZES_ISSUE_GLOBAL = "proactive.prizes.issue.global"

# code -> описание из каталога прав (src/permissions/catalog.py).
PERMISSIONS: tuple[tuple[str, str], ...] = (
    (VIEW_OWN, "Свой баланс баллов, подача достижений, рейтинг и каталог призов"),
    (REPORTS_VIEW_GLOBAL, "Итоги семестра и категории активности студентов"),
    (
        ACHIEVEMENTS_REVIEW_GLOBAL,
        "Проверка поданных достижений и ручное начисление баллов",
    ),
    (
        MANAGE_GLOBAL,
        "Настройка: каталог призов, категории, пороги, семестры, тарифы мероприятий",
    ),
    (PRIZES_ISSUE_GLOBAL, "Обработка заявок на обмен баллов на призы"),
)

_DIRECTION: tuple[str, ...] = (
    REPORTS_VIEW_GLOBAL,
    ACHIEVEMENTS_REVIEW_GLOBAL,
    MANAGE_GLOBAL,
    PRIZES_ISSUE_GLOBAL,
)

# role code -> выдаваемые права; то же, что `_PROACTIVE_ADDITION` в roles.py.
ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "student": (VIEW_OWN,),
    "student_curator": (VIEW_OWN,),
    "teacher": (REPORTS_VIEW_GLOBAL,),
    "curator": (REPORTS_VIEW_GLOBAL,),
    "deputy_department_head": (REPORTS_VIEW_GLOBAL,),
    "department_head": (REPORTS_VIEW_GLOBAL,),
    "academic_office": (REPORTS_VIEW_GLOBAL,),
    "academic_office_head": (REPORTS_VIEW_GLOBAL,),
    "deputy_director": _DIRECTION,
    "director": _DIRECTION,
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
