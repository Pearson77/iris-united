"""Freeze verified alias coverage for durable hybrid queue fallback."""
from alembic import op
import sqlalchemy as sa

revision = "20261020_email_alias_routing"
down_revision = "20261020_email_daily_quota"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("email_deliveries", sa.Column("alias_address", sa.String(254), nullable=False, server_default=""), schema="sender")
    op.add_column("email_deliveries", sa.Column("alias_fingerprint", sa.String(64), nullable=False, server_default=""), schema="sender")
    op.add_column("email_deliveries", sa.Column("covered_recipients", sa.JSON(), nullable=False, server_default="[]"), schema="sender")


def downgrade():
    for column in ("covered_recipients", "alias_fingerprint", "alias_address"):
        op.drop_column("email_deliveries", column, schema="sender")
