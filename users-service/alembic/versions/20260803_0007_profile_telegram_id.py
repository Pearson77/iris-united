
from alembic import op
import sqlalchemy as sa

revision = "0007_profile_telegram_id"
down_revision = "0006_study_group_course"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_profiles_telegram_user_id",
        "profiles",
        ["telegram_user_id"],
        schema=SCHEMA,
    )
    op.create_unique_constraint(
        "uq_users_profiles_telegram_user_id",
        "profiles",
        ["telegram_user_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_users_profiles_telegram_user_id", "profiles", schema=SCHEMA, type_="unique"
    )
    op.drop_index(
        "ix_users_profiles_telegram_user_id", table_name="profiles", schema=SCHEMA
    )
    op.drop_column("profiles", "telegram_user_id", schema=SCHEMA)
