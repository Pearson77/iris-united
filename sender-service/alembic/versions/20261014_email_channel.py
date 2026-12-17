"""Independent email outbox; all historical broadcasts/recurrences opt out."""
from alembic import op
import sqlalchemy as sa

revision = "20261014_email_channel"
down_revision = "20261008_entrants"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("broadcasts", "broadcast_recurrences"):
        op.add_column(table, sa.Column("email_enabled", sa.Boolean(), nullable=False, server_default=sa.false()), schema="sender")
        op.add_column(table, sa.Column("email_actor_id", sa.Integer(), nullable=True), schema="sender")
    op.create_table(
        "email_dispatches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("broadcast_id", sa.Integer(), sa.ForeignKey("sender.broadcasts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("dispatch_key", sa.String(120), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("attachment", sa.LargeBinary(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dispatch_key", name="uq_email_dispatch_key"), schema="sender",
    )
    op.create_index("ix_sender_email_dispatches_broadcast_id", "email_dispatches", ["broadcast_id"], schema="sender")
    op.create_index("ix_sender_email_dispatches_status", "email_dispatches", ["status"], schema="sender")
    op.create_table(
        "email_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dispatch_id", sa.Integer(), sa.ForeignKey("sender.email_dispatches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipient_key", sa.String(512), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("address", sa.String(254), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("message_id", sa.String(120), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("dispatch_id", "recipient_key", name="uq_email_delivery_recipient"), schema="sender",
    )
    op.create_index("ix_sender_email_deliveries_dispatch_id", "email_deliveries", ["dispatch_id"], schema="sender")
    op.create_index("ix_sender_email_deliveries_status", "email_deliveries", ["status"], schema="sender")


def downgrade():
    op.drop_table("email_deliveries", schema="sender")
    op.drop_table("email_dispatches", schema="sender")
    for table in ("broadcast_recurrences", "broadcasts"):
        op.drop_column(table, "email_actor_id", schema="sender")
        op.drop_column(table, "email_enabled", schema="sender")
