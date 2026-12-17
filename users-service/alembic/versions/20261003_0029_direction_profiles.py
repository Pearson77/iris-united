"""Separate academic directions from their profiles and seed the 2026 guide.

The catalogue is independent of departments. Existing rows in ``directions``
actually describe department profile offerings; their IDs and names are kept.
Groups receive the matching official profile without changing their direction IDs.
"""

import json
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "0029_direction_profiles"
down_revision = "0028_subdivision_parent"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.create_table(
        "catalog_directions",
        sa.Column("code", sa.String(16), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        schema=SCHEMA,
    )
    op.create_table(
        "direction_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), unique=True, nullable=True),
        sa.Column("direction_code", sa.String(16), sa.ForeignKey(f"{SCHEMA}.catalog_directions.code", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("education_level_id", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index("ix_users_direction_profiles_direction_code", "direction_profiles", ["direction_code"], schema=SCHEMA)
    op.add_column("directions", sa.Column("catalog_profile_id", sa.Integer(), nullable=True), schema=SCHEMA)
    op.create_index("ix_users_directions_catalog_profile_id", "directions", ["catalog_profile_id"], schema=SCHEMA)
    op.create_foreign_key("fk_users_directions_catalog_profile_id", "directions", "direction_profiles", ["catalog_profile_id"], ["id"], source_schema=SCHEMA, referent_schema=SCHEMA, ondelete="SET NULL")
    op.add_column("study_groups", sa.Column("profile_id", sa.Integer(), nullable=True), schema=SCHEMA)
    op.create_index("ix_users_study_groups_profile_id", "study_groups", ["profile_id"], schema=SCHEMA)
    op.create_foreign_key("fk_users_study_groups_profile_id", "study_groups", "direction_profiles", ["profile_id"], ["id"], source_schema=SCHEMA, referent_schema=SCHEMA, ondelete="SET NULL")

    data_path = Path(__file__).resolve().parents[1] / "catalog" / "mirea_guide_2026.json"
    catalog = json.loads(data_path.read_text(encoding="utf-8"))
    directions = {item["code"]: item["direction"] for item in catalog}
    bind = op.get_bind()
    bind.execute(sa.text(f"INSERT INTO {SCHEMA}.catalog_directions (code, name) VALUES (:code, :name)"),
                 [{"code": code, "name": name} for code, name in directions.items()])
    bind.execute(sa.text(f"""
        INSERT INTO {SCHEMA}.direction_profiles (id, source_id, direction_code, name, education_level_id)
        VALUES (:id, :source_id, :direction_code, :name, :education_level_id)
    """), [{"id": item["source_id"], "source_id": item["source_id"],
              "direction_code": item["code"], "name": item["profile"],
              "education_level_id": item["education_level_id"]} for item in catalog])
    # Existing names are profile names. Match code + name first, so equal names
    # under different programmes never cross-link.
    bind.execute(sa.text(f"""
        UPDATE {SCHEMA}.directions AS d
        SET catalog_profile_id = p.id
        FROM {SCHEMA}.direction_profiles AS p
        WHERE d.code = p.direction_code AND lower(d.name) = lower(p.name)
    """))
    # Correct legacy mistyped codes only when the profile name is unique in the
    # official catalogue. In the 2026 snapshot this fixes two material science rows.
    bind.execute(sa.text(f"""
        UPDATE {SCHEMA}.directions AS d
        SET catalog_profile_id = p.id, code = p.direction_code, updated_at = now()
        FROM (
            SELECT MIN(id) AS id, MIN(direction_code) AS direction_code, lower(name) AS normalized_name
            FROM {SCHEMA}.direction_profiles
            GROUP BY lower(name) HAVING COUNT(*) = 1
        ) AS p
        WHERE d.catalog_profile_id IS NULL AND lower(d.name) = p.normalized_name
    """))
    bind.execute(sa.text(f"""
        UPDATE {SCHEMA}.study_groups AS g SET profile_id = d.catalog_profile_id
        FROM {SCHEMA}.directions AS d
        WHERE g.direction_id = d.id AND d.catalog_profile_id IS NOT NULL
    """))


def downgrade() -> None:
    op.drop_constraint("fk_users_study_groups_profile_id", "study_groups", schema=SCHEMA, type_="foreignkey")
    op.drop_index("ix_users_study_groups_profile_id", table_name="study_groups", schema=SCHEMA)
    op.drop_column("study_groups", "profile_id", schema=SCHEMA)
    op.drop_constraint("fk_users_directions_catalog_profile_id", "directions", schema=SCHEMA, type_="foreignkey")
    op.drop_index("ix_users_directions_catalog_profile_id", table_name="directions", schema=SCHEMA)
    op.drop_column("directions", "catalog_profile_id", schema=SCHEMA)
    op.drop_index("ix_users_direction_profiles_direction_code", table_name="direction_profiles", schema=SCHEMA)
    op.drop_table("direction_profiles", schema=SCHEMA)
    op.drop_table("catalog_directions", schema=SCHEMA)
