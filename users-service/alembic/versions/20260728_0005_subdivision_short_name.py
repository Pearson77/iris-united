
from alembic import op
import sqlalchemy as sa

revision = "0005_subdivision_short_name"
down_revision = "0004_contacts"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "subdivisions",
        sa.Column(
            "short_name", sa.String(length=32), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("subdivisions", "short_name", schema=SCHEMA)
