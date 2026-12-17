"""Store custom imported variables per broadcast recipient."""

import sqlalchemy as sa

from alembic import op

revision = "20260824_recipient_vars"
down_revision = "20260823_chat_entity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "broadcast_targets",
        sa.Column(
            "recipient_variables",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        schema="sender",
    )


def downgrade() -> None:
    op.drop_column("broadcast_targets", "recipient_variables", schema="sender")
