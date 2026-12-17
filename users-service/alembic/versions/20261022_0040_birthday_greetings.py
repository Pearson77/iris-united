"""Per-profile birthday preference; existing people are opted in by default."""
from alembic import op
import sqlalchemy as sa

revision = "0040_birthday_greetings"
down_revision = "0039_staff_appointments"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("profiles", sa.Column("birthday_greetings_enabled", sa.Boolean(),
        nullable=False, server_default=sa.true()), schema="users")


def downgrade():
    op.drop_column("profiles", "birthday_greetings_enabled", schema="users")
