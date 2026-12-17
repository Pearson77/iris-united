"""Открывает куратору-преподавателю его кафедру и закрывает ему «Диалоги».

Портал вводится в эксплуатацию всеми сотрудниками, а не только администрацией.
Куратор-преподаватель до сих пор не видел ни своего подразделения, ни его
направлений, групп и людей — вести группу это мешало, а собственную курируемую
группу он вообще открыть не мог: прав области `structure.groups / view` у него
не было вовсе. Взамен снимается переписка с ботом: раздел «Диалоги» остаётся
руководству кафедры и выше.

`RoleRepository.ensure_seed` доливает новые строки в каталог permissions, но
намеренно не трогает роли, у которых связи уже настроены, — иначе оно затирало
бы ручную правку прав. Поэтому и выдачу, и снятие кодов делает миграция.
"""

from alembic import op
import sqlalchemy as sa

revision = "0024_curator_unit_scope"
down_revision = "0023_messenger_accounts"
branch_labels = None
depends_on = None

SCHEMA = "users"

CURATOR = "curator"

# Новый код каталога: у ресурса `chats` области `curated` до сих пор не было.
NEW_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("chats.view.curated", "Просмотр чатов курируемых учебных групп"),
)

# Выдаётся только «широкий» код: остальные раскрывает closure() по implies
# (например, structure.groups.view.unit -> structure.groups.view.curated).
GRANT: tuple[str, ...] = (
    "profiles.view.unit",
    "structure.subdivisions.view.unit",
    "structure.directions.view.unit",
    "structure.groups.view.unit",
    "chats.view.curated",
)

# Переписка с ботом куратору больше не положена. Снимаются оба кода: `write`
# выдавался ролью напрямую, `view` мог осесть в связях от прошлых миграций.
REVOKE: tuple[str, ...] = (
    "dialogs.write.curated",
    "dialogs.view.curated",
)


def _grant(connection, role_code: str, codes: tuple[str, ...]) -> None:
    for permission_code in codes:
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


def _revoke(connection, role_code: str, codes: tuple[str, ...]) -> None:
    connection.execute(
        sa.text(
            f"""
            DELETE FROM {SCHEMA}.role_permissions AS rp
            USING {SCHEMA}.roles AS r, {SCHEMA}.permissions AS p
            WHERE rp.role_id = r.id
              AND rp.permission_id = p.id
              AND r.code = :role_code
              AND p.code = ANY(:codes)
            """
        ),
        {"role_code": role_code, "codes": list(codes)},
    )


def upgrade() -> None:
    connection = op.get_bind()
    for code, description in NEW_PERMISSIONS:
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
    _grant(connection, CURATOR, GRANT)
    _revoke(connection, CURATOR, REVOKE)


def downgrade() -> None:
    connection = op.get_bind()
    _revoke(connection, CURATOR, GRANT)
    _grant(connection, CURATOR, ("dialogs.write.curated",))
    connection.execute(
        sa.text(f"DELETE FROM {SCHEMA}.permissions WHERE code = ANY(:codes)"),
        {"codes": [code for code, _ in NEW_PERMISSIONS]},
    )
