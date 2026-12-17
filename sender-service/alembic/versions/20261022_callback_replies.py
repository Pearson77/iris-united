"""Durable broadcast replies and two-minute group cleanup."""
from alembic import op
import sqlalchemy as sa
revision = "20261022_callback_replies"
down_revision = "20261020_email_alias_routing"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("callback_replies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("event_key", sa.String(64), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.String(120)),
        sa.Column("thread_id", sa.BigInteger()),
        sa.Column("profile_id", sa.Integer()),
        sa.Column("broadcast_id", sa.Integer(), nullable=False),
        sa.Column("reply_text", sa.Text(), nullable=False),
        sa.Column("keyboard", sa.JSON()),
        sa.Column("message_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("delete_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("survey_points", sa.Integer(), nullable=False),
        sa.Column("survey_title", sa.String(255), nullable=False),
        sa.Column("award_pending", sa.Boolean(), nullable=False),
        sa.Column("award_result", sa.JSON()),
        sa.Column("award_attempts", sa.Integer(), nullable=False),
        sa.Column("award_available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("channel", "event_key", name="uq_callback_reply_event"), schema="sender")
    op.create_index("ix_callback_reply_due", "callback_replies", ["status", "available_at"], schema="sender")
    op.create_index("ix_callback_reply_delete", "callback_replies", ["status", "delete_at"], schema="sender")
    op.create_index("ix_callback_reply_actor", "callback_replies", ["channel", "user_id", "broadcast_id", "created_at"], schema="sender")
    op.create_index("ix_callback_reply_award", "callback_replies", ["award_pending", "award_available_at"], schema="sender")

def downgrade():
    op.drop_table("callback_replies", schema="sender")
