
from alembic import op
import sqlalchemy as sa

revision = "0008_study_group_headman"
down_revision = "0007_profile_telegram_id"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "study_groups",
        sa.Column("headman_profile_id", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_study_groups_headman_profile_id",
        "study_groups",
        ["headman_profile_id"],
        schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_study_groups_headman_profile_id_profiles",
        "study_groups",
        "profiles",
        ["headman_profile_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_study_groups_headman_profile_id_profiles",
        "study_groups",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_index(
        "ix_users_study_groups_headman_profile_id",
        table_name="study_groups",
        schema=SCHEMA,
    )
    op.drop_column("study_groups", "headman_profile_id", schema=SCHEMA)
