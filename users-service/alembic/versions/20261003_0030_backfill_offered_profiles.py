"""Expose existing department offerings absent from the admissions guide.

Revision ID: 0030_backfill_offered_profiles
Revises: 0029_direction_profiles
"""

from alembic import op
import sqlalchemy as sa

revision = "0030_backfill_offered_profiles"
down_revision = "0029_direction_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # Legacy directions are department offerings. Their names are profile names;
    # create catalogue entries only where the migration from the guide missed one.
    bind.execute(sa.text("""
        INSERT INTO users.catalog_directions (code, name)
        SELECT DISTINCT ON (d.code) d.code, d.name
        FROM users.directions d
        WHERE d.code <> ''
          AND NOT EXISTS (
              SELECT 1 FROM users.catalog_directions c WHERE c.code = d.code
          )
        ORDER BY d.code, d.id
    """))
    bind.execute(sa.text("""
        INSERT INTO users.direction_profiles
            (direction_code, name, source_id, education_level_id)
        SELECT DISTINCT ON (d.code, lower(d.name)) d.code, d.name, NULL, NULL
        FROM users.directions d
        WHERE d.code <> '' AND d.catalog_profile_id IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM users.direction_profiles p
              WHERE p.direction_code = d.code AND lower(p.name) = lower(d.name)
          )
        ORDER BY d.code, lower(d.name), d.id
    """))
    bind.execute(sa.text("""
        UPDATE users.directions d
        SET catalog_profile_id = p.id
        FROM users.direction_profiles p
        WHERE d.catalog_profile_id IS NULL AND d.code = p.direction_code
          AND lower(d.name) = lower(p.name)
    """))


def downgrade() -> None:
    # Keep department data and its links. Removing them would erase offerings
    # created since this migration ran.
    pass
