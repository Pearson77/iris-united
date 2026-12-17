
from alembic import op
import sqlalchemy as sa

revision = "0006_study_group_course"
down_revision = "0005_subdivision_short_name"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "study_groups",
        sa.Column("course", sa.SmallInteger(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "study_groups",
        sa.Column(
            "education_level", sa.String(length=16), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_study_groups_course", "study_groups", ["course"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_index(
        "ix_users_study_groups_course", table_name="study_groups", schema=SCHEMA
    )
    op.drop_column("study_groups", "education_level", schema=SCHEMA)
    op.drop_column("study_groups", "course", schema=SCHEMA)
