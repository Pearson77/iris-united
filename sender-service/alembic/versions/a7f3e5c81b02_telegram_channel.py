
from alembic import op
import sqlalchemy as sa

revision = "a7f3e5c81b02"
down_revision = "d4a1f7b9c2e0"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:

    op.add_column(
        "broadcast_delivery_plan",
        sa.Column("recipient_telegram_user_id", sa.BigInteger(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "broadcast_delivery_plan",
        sa.Column("telegram_message_id", sa.String(length=255), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sender_broadcast_delivery_plan_recipient_telegram_user_id",
        "broadcast_delivery_plan",
        ["recipient_telegram_user_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sender_broadcast_delivery_plan_telegram_message_id",
        "broadcast_delivery_plan",
        ["telegram_message_id"],
        schema=SCHEMA,
    )

    op.add_column(
        "broadcast_log",
        sa.Column(
            "channel", sa.String(length=20), nullable=False, server_default="max"
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "broadcast_log",
        sa.Column("recipient_telegram_user_id", sa.BigInteger(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sender_broadcast_log_channel", "broadcast_log", ["channel"], schema=SCHEMA
    )
    op.create_index(
        "ix_sender_broadcast_log_recipient_telegram_user_id",
        "broadcast_log",
        ["recipient_telegram_user_id"],
        schema=SCHEMA,
    )

    op.add_column(
        "broadcasts",
        sa.Column("telegram_file_id", sa.String(length=255), nullable=True),
        schema=SCHEMA,
    )

    op.alter_column(
        "broadcast_button_responses",
        "employee_id",
        existing_type=sa.Integer(),
        nullable=True,
        schema=SCHEMA,
    )
    op.add_column(
        "broadcast_button_responses",
        sa.Column("recipient_profile_id", sa.Integer(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "broadcast_button_responses",
        sa.Column(
            "channel", sa.String(length=20), nullable=False, server_default="max"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sender_broadcast_button_responses_recipient_profile_id",
        "broadcast_button_responses",
        ["recipient_profile_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_sender_broadcast_button_responses_recipient_profile_id",
        table_name="broadcast_button_responses",
        schema=SCHEMA,
    )
    op.drop_column("broadcast_button_responses", "channel", schema=SCHEMA)
    op.drop_column("broadcast_button_responses", "recipient_profile_id", schema=SCHEMA)
    op.alter_column(
        "broadcast_button_responses",
        "employee_id",
        existing_type=sa.Integer(),
        nullable=False,
        schema=SCHEMA,
    )

    op.drop_column("broadcasts", "telegram_file_id", schema=SCHEMA)

    op.drop_index(
        "ix_sender_broadcast_log_recipient_telegram_user_id",
        table_name="broadcast_log",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_sender_broadcast_log_channel", table_name="broadcast_log", schema=SCHEMA
    )
    op.drop_column("broadcast_log", "recipient_telegram_user_id", schema=SCHEMA)
    op.drop_column("broadcast_log", "channel", schema=SCHEMA)

    op.drop_index(
        "ix_sender_broadcast_delivery_plan_telegram_message_id",
        table_name="broadcast_delivery_plan",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_sender_broadcast_delivery_plan_recipient_telegram_user_id",
        table_name="broadcast_delivery_plan",
        schema=SCHEMA,
    )
    op.drop_column("broadcast_delivery_plan", "telegram_message_id", schema=SCHEMA)
    op.drop_column(
        "broadcast_delivery_plan", "recipient_telegram_user_id", schema=SCHEMA
    )
