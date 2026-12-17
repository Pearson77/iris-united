"""Заводит домен «Мероприятия» и выдаёт его права встроенным ролям.

`RoleRepository.ensure_seed` доливает новые строки в каталог permissions, но
намеренно не трогает роли, у которых связи уже настроены: иначе оно затирало бы
ручную правку прав. На живой базе это означает, что одного дописывания кодов в
`ROLE_DEFAULT_PERMISSIONS` недостаточно — заведующий вкладку просто не увидит.
Поэтому новые коды встроенным ролям выдаёт миграция.
"""

from alembic import op
import sqlalchemy as sa

revision = "0026_events_permissions"
down_revision = "0025_account_last_login"
branch_labels = None
depends_on = None

SCHEMA = "users"

# code -> описание из каталога прав (src/permissions/catalog.py).
PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("events.view.own", "Просмотр мероприятий, где человек ответственный"),
    ("events.view.unit", "Просмотр мероприятий своей кафедры"),
    ("events.manage.unit", "Ведение мероприятий кафедры: документы, участники, даты"),
    ("events.view.global", "Просмотр всех мероприятий института"),
    ("events.manage.global", "Ведение любых мероприятий института"),
    (
        "events.plan.manage.global",
        "Импорт плана мероприятий и правка плановых полей",
    ),
    (
        "events.review.global",
        "Приёмка мероприятий: принять или вернуть на доработку",
    ),
    (
        "events.reports.view.global",
        "Сводные отчёты и мониторинги по мероприятиям института",
    ),
)

# Выдаётся «широкий» код, остальные раскрывает closure() по implies. Исключение —
# план, приёмка и отчёты: они не выводятся из manage.global, это отдельные
# действия дирекции, и выдавать их надо явно.
ROLE_GRANTS: tuple[tuple[str, str], ...] = (
    # Кафедра: куратор и рядовой сотрудник смотрят, руководство ведёт.
    ("curator", "events.view.unit"),
    ("deputy_department_head", "events.manage.unit"),
    ("department_head", "events.manage.unit"),
    # Учебный отдел смотрит институт и отчёты, но не принимает и план не правит.
    ("academic_office", "events.view.global"),
    ("academic_office", "events.reports.view.global"),
    # Дирекция: всё, включая приёмку и импорт плана.
    ("deputy_director", "events.manage.global"),
    ("deputy_director", "events.plan.manage.global"),
    ("deputy_director", "events.review.global"),
    ("deputy_director", "events.reports.view.global"),
    ("director", "events.manage.global"),
    ("director", "events.plan.manage.global"),
    ("director", "events.review.global"),
    ("director", "events.reports.view.global"),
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
