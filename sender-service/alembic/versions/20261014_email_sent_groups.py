"""Group list recipients and independent IMAP Sent archival."""
from alembic import op
import sqlalchemy as sa

revision = "20261014_email_sent_groups"
down_revision = "20261014_group_multichannel"
branch_labels = None
depends_on = None


def upgrade():
    columns = [
        sa.Column("group_id", sa.Integer(), nullable=True),
        sa.Column("recipient_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("smtp_message", sa.LargeBinary(), nullable=True),
        sa.Column("sent_copy_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("sent_copy_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("sent_copy_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_copy_available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("sent_copy_lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_copied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_copy_folder", sa.String(512), nullable=False, server_default=""),
    ]
    for column in columns:
        op.add_column("email_deliveries", column, schema="sender")
    op.create_index("ix_sender_email_deliveries_sent_copy_status", "email_deliveries", ["sent_copy_status"], schema="sender")


def downgrade():
    op.drop_index("ix_sender_email_deliveries_sent_copy_status", table_name="email_deliveries", schema="sender")
    for name in ("sent_copy_folder", "sent_copied_at", "sent_copy_lease_until", "sent_copy_available_at",
                 "sent_copy_attempts", "sent_copy_error", "sent_copy_status", "smtp_message", "recipient_name", "group_id"):
        op.drop_column("email_deliveries", name, schema="sender")
