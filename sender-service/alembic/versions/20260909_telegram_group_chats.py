"""Allow one conversation per messenger channel and study group."""

from alembic import op

revision = "20260909_telegram_group_chats"
down_revision = "20260903_button_response_name"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.drop_constraint(
        "uq_conversations_study_group",
        "conversations",
        schema=SCHEMA,
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_conversations_channel_study_group",
        "conversations",
        ["channel", "study_group_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_conversations_channel_study_group",
        "conversations",
        schema=SCHEMA,
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_conversations_study_group",
        "conversations",
        ["study_group_id"],
        schema=SCHEMA,
    )
