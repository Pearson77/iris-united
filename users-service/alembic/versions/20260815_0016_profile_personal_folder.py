"""store a link to the person's own cloud folder

У кураторов-преподавателей есть личная папка в облаке МИРЭА с документами по
курируемым группам, и её адрес до сих пор жил только в рабочей таблице кафедры.
Колонка хранит его рядом с профилем, чтобы ссылка приезжала вместе с карточкой
человека, а не искалась в чужом файле.

Колонка nullable=False с server_default='': пустая строка означает «папки нет»,
поэтому существующие профили мигрируют без backfill.

Revision ID: 0016_profile_personal_folder
Revises: 0015_query_indexes
Create Date: 2026-08-15

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0016_profile_personal_folder"
down_revision = "0015_query_indexes"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column(
            "personal_folder_url", sa.String(512), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("profiles", "personal_folder_url", schema=SCHEMA)
