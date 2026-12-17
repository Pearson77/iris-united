"""Durable, annual MAX group birthday outbox."""
from alembic import op
import sqlalchemy as sa

revision = "20261022_birthday_queue"
down_revision = "20261022_unique_survey_votes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("birthday_schedule",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("first_due_at", sa.DateTime(timezone=True)),
        sa.Column("last_tick_at", sa.DateTime(timezone=True)),
        sa.Column("last_planned_date", sa.Date()),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint("id = 1", name="ck_birthday_schedule_singleton"), schema="sender")
    op.create_table("birthday_media",
        sa.Column("bot_id", sa.BigInteger(), primary_key=True),
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("token", sa.Text(), nullable=False, server_default=""),
        sa.Column("ready_at", sa.DateTime(timezone=True)), schema="sender")
    op.create_table("birthday_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("occurrence_year", sa.Integer(), nullable=False),
        sa.Column("occurrence_date", sa.Date(), nullable=False),
        sa.Column("study_group_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("sender.conversations.id", ondelete="SET NULL")),
        sa.Column("max_chat_id", sa.String(120), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("card_sha256", sa.String(64), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.String(36)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("preparation_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("message_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("profile_id", "occurrence_year", "max_chat_id", name="uq_birthday_delivery_occurrence"), schema="sender")
    op.create_index("ix_birthday_delivery_due", "birthday_deliveries", ["status", "available_at"], schema="sender")
    op.create_table("birthday_chat_slots",
        sa.Column("max_chat_id", sa.String(120), primary_key=True),
        sa.Column("next_send_at", sa.DateTime(timezone=True), nullable=False), schema="sender")


def downgrade():
    op.drop_table("birthday_chat_slots", schema="sender")
    op.drop_table("birthday_deliveries", schema="sender")
    op.drop_table("birthday_media", schema="sender")
    op.drop_table("birthday_schedule", schema="sender")
