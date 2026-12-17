
from alembic import op
import sqlalchemy as sa

revision = "0003_direction_code"
down_revision = "0002_org_structure"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "directions",
        sa.Column("code", sa.String(length=16), nullable=False, server_default=""),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("directions", "code", schema=SCHEMA)
