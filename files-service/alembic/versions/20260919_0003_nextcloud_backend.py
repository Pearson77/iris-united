"""Второй бэкенд хранения: NextCloud рядом с приватным S3.

Существующие файлы заведены до его появления и лежат в S3 — отсюда
`server_default='s3'`, а не NULL: «неизвестно где» такого значения не бывает.
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_nextcloud_backend"
down_revision = "0002_files_query_indexes"
branch_labels = None
depends_on = None

SCHEMA = "files"


def upgrade() -> None:
    op.add_column(
        "stored_files",
        sa.Column("backend", sa.String(length=16), nullable=False, server_default="s3"),
        schema=SCHEMA,
    )
    op.add_column(
        "stored_files",
        sa.Column(
            "external_url", sa.String(length=1024), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )
    # Уборка документов мероприятий по кафедрам и мониторинг битых ссылок
    # ходят по бэкенду и категории вместе.
    op.create_index(
        "ix_files_backend_category",
        "stored_files",
        ["backend", "category"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_files_backend_category", "stored_files", schema=SCHEMA)
    op.drop_column("stored_files", "external_url", schema=SCHEMA)
    op.drop_column("stored_files", "backend", schema=SCHEMA)
