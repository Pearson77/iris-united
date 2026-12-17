"""student attributes on the profile: birth date, personal number, funding type

Данные обучающихся приезжают из учебных ведомостей, и три их поля до сих пор
жили только в Excel: дата рождения, личный номер и вид затрат (бюджет / по
договору). Колонки кладут их рядом с профилем, чтобы импорт
(`iris-platform/scripts/import_students.py`) писал человека целиком.

`birth_date` nullable: у сотрудников и у профилей, заведённых ботом по ФИО, даты
взять неоткуда, а пустой даты не существует. `personal_number` и `funding_type`
— nullable=False с server_default='': пустая строка означает «нет значения»,
поэтому существующие профили мигрируют без backfill.

UNIQUE на `personal_number` намеренно нет: у непричастных профилей он пуст, а
дубли в ведомостях разбирает импорт — он их показывает и людей не сливает.
Индекс нужен ему же: повторный прогон ищет профиль по номеру.

Revision ID: 0017_profile_student_fields
Revises: 0016_profile_personal_folder
Create Date: 2026-08-15

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0017_profile_student_fields"
down_revision = "0016_profile_personal_folder"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("birth_date", sa.Date(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "profiles",
        sa.Column(
            "personal_number", sa.String(32), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "profiles",
        sa.Column("funding_type", sa.String(16), nullable=False, server_default=""),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_profiles_personal_number",
        "profiles",
        ["personal_number"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_profiles_personal_number", table_name="profiles", schema=SCHEMA)
    op.drop_column("profiles", "funding_type", schema=SCHEMA)
    op.drop_column("profiles", "personal_number", schema=SCHEMA)
    op.drop_column("profiles", "birth_date", schema=SCHEMA)
