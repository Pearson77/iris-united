
from alembic import op
import sqlalchemy as sa

revision = "0009_profile_avatar"
down_revision = "0008_study_group_headman"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("avatar_file_id", sa.BigInteger(), nullable=True),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("profiles", "avatar_file_id", schema=SCHEMA)
