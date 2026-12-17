"""Подчинённость подразделений.

Колонка `parent_id` — ссылка на вышестоящее подразделение (NULL — верх
иерархии, SET NULL при удалении вышестоящего).

Начальная иерархия: директорату подчиняются все кафедры и учебный отдел.
Проставляется только тем, у кого вышестоящего ещё нет, и только если
директорат найден однозначно. Лаборатории и центры миграция не трогает —
к какой кафедре они относятся, знает только администратор.

Параметров в запросах нет намеренно: литералы не упираются в вывод типов
asyncpg (см. 0027).
"""

from alembic import op
import sqlalchemy as sa

revision = "0028_subdivision_parent"
down_revision = "0027_subdivision_head"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "subdivisions",
        sa.Column("parent_id", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_subdivisions_parent_id",
        "subdivisions",
        ["parent_id"],
        schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_subdivisions_parent_id_subdivisions",
        "subdivisions",
        "subdivisions",
        ["parent_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )

    op.get_bind().execute(
        sa.text(
            f"""
            WITH directorate AS (
                SELECT id FROM {SCHEMA}.subdivisions
                WHERE type = 'administration'
                  AND (slug = 'direktorat' OR name = 'Директорат')
            )
            UPDATE {SCHEMA}.subdivisions AS s
            SET parent_id = (SELECT id FROM directorate), updated_at = now()
            WHERE (SELECT COUNT(*) FROM directorate) = 1
              AND s.parent_id IS NULL
              AND s.id <> (SELECT id FROM directorate)
              AND (
                  s.type = 'department'
                  OR (s.type = 'administration'
                      AND (s.slug = 'uchebnyy-otdel' OR s.name = 'Учебный отдел'))
              )
            """
        )
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_subdivisions_parent_id_subdivisions",
        "subdivisions",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_index(
        "ix_users_subdivisions_parent_id",
        table_name="subdivisions",
        schema=SCHEMA,
    )
    op.drop_column("subdivisions", "parent_id", schema=SCHEMA)
