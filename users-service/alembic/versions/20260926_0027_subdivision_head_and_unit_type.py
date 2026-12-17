"""Руководитель подразделения и три типа подразделений.

Тип `unit` («Подразделение») появляется только в коде: колонка `type` —
свободный varchar, и схему он не меняет. Здесь — колонка руководителя и
состав администрации: администрация сайта, директорат, учебный отдел.

Прежняя единственная «Администрация» (slug `administratsiya`) становится
«Администрацией сайта» — slug сохраняется, по нему её узнаёт `ensure_seed`.
Директорат и учебный отдел заводятся, только если их ещё нет под тем же
названием: вручную созданные записи не дублируются. Кафедры, которые на деле
лаборатории или центры, миграция не трогает — тип им меняет администратор.
"""

from alembic import op
import sqlalchemy as sa

revision = "0027_subdivision_head"
down_revision = "0026_events_permissions"
branch_labels = None
depends_on = None

SCHEMA = "users"

ADMINISTRATION_SLUG = "administratsiya"
ADMINISTRATION_OLD_NAME = "Администрация"
ADMINISTRATION_NEW_NAME = "Администрация сайта"
NEW_ADMINISTRATION_UNITS: tuple[tuple[str, str], ...] = (
    ("Директорат", "direktorat"),
    ("Учебный отдел", "uchebnyy-otdel"),
)


def upgrade() -> None:
    op.add_column(
        "subdivisions",
        sa.Column("head_profile_id", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_subdivisions_head_profile_id",
        "subdivisions",
        ["head_profile_id"],
        schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_subdivisions_head_profile_id_profiles",
        "subdivisions",
        "profiles",
        ["head_profile_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )

    connection = op.get_bind()
    connection.execute(
        sa.text(
            f"""
            UPDATE {SCHEMA}.subdivisions
            SET name = :new_name, updated_at = now()
            WHERE slug = :slug AND name = :old_name
            """
        ),
        {
            "slug": ADMINISTRATION_SLUG,
            "old_name": ADMINISTRATION_OLD_NAME,
            "new_name": ADMINISTRATION_NEW_NAME,
        },
    )
    # Раньше карточка кафедры сама брала руководителем её заведующего по роли.
    # Чтобы после выката руководители не пропали, переносим единственного
    # заведующего кафедры; где их несколько или нет — назначит администратор.
    connection.execute(
        sa.text(
            f"""
            UPDATE {SCHEMA}.subdivisions AS s
            SET head_profile_id = heads.profile_id, updated_at = now()
            FROM (
                SELECT ps.subdivision_id, MIN(ps.profile_id) AS profile_id
                FROM {SCHEMA}.profile_subdivisions AS ps
                JOIN {SCHEMA}.profile_roles AS pr ON pr.profile_id = ps.profile_id
                JOIN {SCHEMA}.roles AS r ON r.id = pr.role_id
                WHERE r.code = 'department_head'
                GROUP BY ps.subdivision_id
                HAVING COUNT(DISTINCT ps.profile_id) = 1
            ) AS heads
            WHERE s.id = heads.subdivision_id
              AND s.type = 'department'
              AND s.head_profile_id IS NULL
            """
        )
    )
    # Приведения типов обязательны: параметр стоит и в списке SELECT, и в WHERE,
    # asyncpg выводит для него text и varchar сразу и падает с
    # AmbiguousParameterError («inconsistent types deduced for parameter»).
    for name, slug in NEW_ADMINISTRATION_UNITS:
        connection.execute(
            sa.text(
                f"""
                INSERT INTO {SCHEMA}.subdivisions
                    (name, short_name, slug, type, created_at, updated_at)
                SELECT CAST(:name AS VARCHAR), '', CAST(:slug AS VARCHAR),
                       'administration', now(), now()
                WHERE NOT EXISTS (
                    SELECT 1 FROM {SCHEMA}.subdivisions
                    WHERE name = CAST(:name AS VARCHAR)
                       OR slug = CAST(:slug AS VARCHAR)
                )
                """
            ),
            {"name": name, "slug": slug},
        )


def downgrade() -> None:
    # Заведённые записи не удаляются: к ним уже могли привязать сотрудников,
    # а каскад снёс бы эти связи.
    connection = op.get_bind()
    connection.execute(
        sa.text(
            f"""
            UPDATE {SCHEMA}.subdivisions
            SET name = :old_name, updated_at = now()
            WHERE slug = :slug AND name = :new_name
            """
        ),
        {
            "slug": ADMINISTRATION_SLUG,
            "old_name": ADMINISTRATION_OLD_NAME,
            "new_name": ADMINISTRATION_NEW_NAME,
        },
    )
    # Тип «Подразделение» прежний код не знает — возвращаем такие записи в кафедры.
    connection.execute(
        sa.text(
            f"UPDATE {SCHEMA}.subdivisions SET type = 'department' WHERE type = 'unit'"
        )
    )
    op.drop_constraint(
        "fk_subdivisions_head_profile_id_profiles",
        "subdivisions",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_index(
        "ix_users_subdivisions_head_profile_id",
        table_name="subdivisions",
        schema=SCHEMA,
    )
    op.drop_column("subdivisions", "head_profile_id", schema=SCHEMA)
