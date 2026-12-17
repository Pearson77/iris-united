"""Optimize owner/category listing and filename search."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_files_query_indexes"
down_revision = "0001_files_initial"
branch_labels = None
depends_on = None

SCHEMA = "files"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for name, columns in (
        (
            "ix_files_owner_created",
            ["owner_profile_id", sa.text("created_at DESC"), sa.text("id DESC")],
        ),
        (
            "ix_files_owner_category_created",
            [
                "owner_profile_id",
                "category",
                sa.text("created_at DESC"),
                sa.text("id DESC"),
            ],
        ),
        (
            "ix_files_category_created",
            ["category", sa.text("created_at DESC"), sa.text("id DESC")],
        ),
    ):
        op.create_index(name, "stored_files", columns, schema=SCHEMA)
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        f"CREATE INDEX ix_files_filename_trgm ON {SCHEMA}.stored_files "
        "USING gin (original_filename gin_trgm_ops)"
    )
    for index_name in (
        "ix_files_stored_files_category",
        "ix_files_stored_files_owner_profile_id",
        "ix_files_stored_files_created_at",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
    op.execute(
        f"ALTER TABLE {SCHEMA}.stored_files SET "
        "(autovacuum_vacuum_scale_factor = 0.10, "
        "autovacuum_analyze_scale_factor = 0.05)"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        f"ALTER TABLE {SCHEMA}.stored_files RESET "
        "(autovacuum_vacuum_scale_factor, autovacuum_analyze_scale_factor)"
    )
    for index_name in (
        "ix_files_filename_trgm",
        "ix_files_category_created",
        "ix_files_owner_category_created",
        "ix_files_owner_created",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
