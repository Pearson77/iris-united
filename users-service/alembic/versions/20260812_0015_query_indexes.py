"""Optimize membership, session, ordering, and substring queries."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0015_query_indexes"
down_revision = "0014_bot_hooks_permission"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    indexes = (
        ("ix_role_permissions_permission_role", "role_permissions", ["permission_id", "role_id"]),
        ("ix_profile_roles_role_profile", "profile_roles", ["role_id", "profile_id"]),
        (
            "ix_profile_subdivisions_subdivision_profile",
            "profile_subdivisions",
            ["subdivision_id", "profile_id"],
        ),
        ("ix_curator_groups_group_profile", "curator_groups", ["study_group_id", "profile_id"]),
        ("ix_profile_contacts_contact_profile", "profile_contacts", ["contact_id", "profile_id"]),
        ("ix_profiles_full_name_id", "profiles", ["full_name", "id"]),
        (
            "ix_study_groups_direction_course_title",
            "study_groups",
            ["direction_id", "course", "title", "id"],
        ),
        (
            "ix_study_groups_course_level_direction",
            "study_groups",
            ["course", "education_level", "direction_id"],
        ),
        (
            "ix_access_sessions_account_expires",
            "access_sessions",
            ["account_id", sa.text("expires_at DESC")],
        ),
        ("ix_access_sessions_expires", "access_sessions", ["expires_at"]),
        (
            "ix_refresh_sessions_account_created",
            "refresh_sessions",
            [
                "account_id",
                sa.text("created_at DESC NULLS LAST"),
                sa.text("expires_at DESC"),
            ],
        ),
        ("ix_refresh_sessions_expires", "refresh_sessions", ["expires_at"]),
    )
    for name, table, columns in indexes:
        op.create_index(name, table, columns, schema=SCHEMA)

    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        f"CREATE INDEX ix_profiles_full_name_trgm ON {SCHEMA}.profiles "
        "USING gin (full_name gin_trgm_ops)"
    )
    op.execute(
        f"CREATE INDEX ix_study_groups_title_trgm ON {SCHEMA}.study_groups "
        "USING gin (title gin_trgm_ops)"
    )

    for index_name in (
        "ix_users_roles_code",
        "ix_users_permissions_code",
        "ix_users_profiles_max_user_id",
        "ix_users_profiles_telegram_user_id",
        "ix_users_accounts_username",
        "ix_users_subdivisions_slug",
        "ix_users_directions_slug",
        "ix_users_study_groups_slug",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
    for table in ("access_sessions", "refresh_sessions"):
        op.execute(
            f"ALTER TABLE {SCHEMA}.{table} SET "
            "(autovacuum_vacuum_scale_factor = 0.05, "
            "autovacuum_analyze_scale_factor = 0.02)"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in ("access_sessions", "refresh_sessions"):
        op.execute(
            f"ALTER TABLE {SCHEMA}.{table} RESET "
            "(autovacuum_vacuum_scale_factor, autovacuum_analyze_scale_factor)"
        )
    for index_name in (
        "ix_study_groups_title_trgm",
        "ix_profiles_full_name_trgm",
        "ix_refresh_sessions_expires",
        "ix_refresh_sessions_account_created",
        "ix_access_sessions_expires",
        "ix_access_sessions_account_expires",
        "ix_study_groups_course_level_direction",
        "ix_study_groups_direction_course_title",
        "ix_profiles_full_name_id",
        "ix_profile_contacts_contact_profile",
        "ix_curator_groups_group_profile",
        "ix_profile_subdivisions_subdivision_profile",
        "ix_profile_roles_role_profile",
        "ix_role_permissions_permission_role",
    ):
        op.execute(f"DROP INDEX IF EXISTS {SCHEMA}.{index_name}")
