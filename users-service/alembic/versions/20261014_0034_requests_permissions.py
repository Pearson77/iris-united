"""Заводит домен «Заявки» и выдаёт его права ролям.

Как и с мероприятиями (`0026_events_permissions`), одного дописывания кодов в
`ROLE_DEFAULT_PERMISSIONS` на живой базе мало: роли с настроенными связями сидинг
не трогает. Подать заявку может любой, поэтому `requests.create.own` получают все
роли, кроме `admin` (ему всё даёт `system.admin`), включая заведённые вручную.
Рассмотрение -- директору и заместителю; администрации сайта его выдают личным
правом.
"""

from alembic import op
import sqlalchemy as sa

revision = "0034_requests_permissions"
down_revision = "0033_group_mailing_email"
branch_labels = None
depends_on = None

SCHEMA = "users"

CREATE_OWN = "requests.create.own"
MANAGE_GLOBAL = "requests.manage.global"

# code -> описание из каталога прав (src/permissions/catalog.py).
PERMISSIONS: tuple[tuple[str, str], ...] = (
    (CREATE_OWN, "Подача заявок и просмотр своих заявок"),
    (MANAGE_GLOBAL, "Рассмотрение всех заявок: просмотр и смена статуса"),
)

MANAGER_ROLES: tuple[str, ...] = ("deputy_director", "director")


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

    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.role_permissions (role_id, permission_id)
            SELECT r.id, p.id
            FROM {SCHEMA}.roles AS r, {SCHEMA}.permissions AS p
            WHERE r.code <> 'admin' AND p.code = CAST(:permission_code AS VARCHAR)
            ON CONFLICT (role_id, permission_id) DO NOTHING
            """
        ),
        {"permission_code": CREATE_OWN},
    )
    for role_code in MANAGER_ROLES:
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
            {"role_code": role_code, "permission_code": MANAGE_GLOBAL},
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
