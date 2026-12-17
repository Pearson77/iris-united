
from alembic import op
import sqlalchemy as sa

revision = "0002_org_structure"
down_revision = "0001_users_initial"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.create_table(
        "subdivisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column(
            "type", sa.String(length=32), nullable=False, server_default="department"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_users_subdivisions_slug"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_subdivisions_slug", "subdivisions", ["slug"], schema=SCHEMA
    )

    op.create_table(
        "directions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "group_prefix", sa.String(length=4), nullable=False, server_default=""
        ),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column(
            "subdivision_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_users_directions_slug"),
        schema=SCHEMA,
    )
    op.create_index("ix_users_directions_slug", "directions", ["slug"], schema=SCHEMA)
    op.create_index(
        "ix_users_directions_subdivision_id",
        "directions",
        ["subdivision_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "study_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column(
            "direction_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.directions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_users_study_groups_slug"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_study_groups_slug", "study_groups", ["slug"], schema=SCHEMA
    )
    op.create_index(
        "ix_users_study_groups_direction_id",
        "study_groups",
        ["direction_id"],
        schema=SCHEMA,
    )

    op.add_column(
        "profiles",
        sa.Column("study_group_id", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_users_profiles_study_group_id",
        "profiles",
        "study_groups",
        ["study_group_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_users_profiles_study_group_id",
        "profiles",
        ["study_group_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "profile_subdivisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "subdivision_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.subdivisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "profile_id",
            "subdivision_id",
            name="uq_profile_subdivisions_profile_subdivision",
        ),
        schema=SCHEMA,
    )

    op.create_table(
        "curator_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "study_group_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.study_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "profile_id", "study_group_id", name="uq_curator_groups_profile_group"
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("curator_groups", schema=SCHEMA)
    op.drop_table("profile_subdivisions", schema=SCHEMA)
    op.drop_index(
        "ix_users_profiles_study_group_id", table_name="profiles", schema=SCHEMA
    )
    op.drop_constraint(
        "fk_users_profiles_study_group_id",
        "profiles",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_column("profiles", "study_group_id", schema=SCHEMA)
    op.drop_table("study_groups", schema=SCHEMA)
    op.drop_table("directions", schema=SCHEMA)
    op.drop_table("subdivisions", schema=SCHEMA)
