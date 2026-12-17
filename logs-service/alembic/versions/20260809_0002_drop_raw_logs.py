"""Remove product storage for operational raw logs.

Operational logs remain in Docker stdout and are read directly by Dozzle.
The logs-service database retains only audit actions and bot hook events.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_drop_raw_logs"
down_revision = "0001_logs_initial"
branch_labels = None
depends_on = None

SCHEMA = "logs"


def upgrade() -> None:
    op.drop_table("raw_logs", schema=SCHEMA)


def downgrade() -> None:
    op.create_table(
        "raw_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("service", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("level", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("logger", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("exc_text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "extra_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_raw_logs_created_at", "raw_logs", ["created_at"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_raw_logs_service", "raw_logs", ["service"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_raw_logs_level", "raw_logs", ["level"], schema=SCHEMA
    )
