
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "9f1c1d0e6a12"
down_revision: Union[str, None] = "c7d9f8e2a0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "action_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column(
            "actor_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("entity_type", sa.String(length=120), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "details_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_action_logs_action"), "action_logs", ["action"])
    op.create_index(op.f("ix_action_logs_actor_id"), "action_logs", ["actor_id"])
    op.create_index(op.f("ix_action_logs_actor_name"), "action_logs", ["actor_name"])
    op.create_index(op.f("ix_action_logs_actor_type"), "action_logs", ["actor_type"])
    op.create_index(op.f("ix_action_logs_created_at"), "action_logs", ["created_at"])
    op.create_index(op.f("ix_action_logs_entity_id"), "action_logs", ["entity_id"])
    op.create_index(op.f("ix_action_logs_entity_type"), "action_logs", ["entity_type"])


def downgrade() -> None:
    op.drop_index(op.f("ix_action_logs_entity_type"), table_name="action_logs")
    op.drop_index(op.f("ix_action_logs_entity_id"), table_name="action_logs")
    op.drop_index(op.f("ix_action_logs_created_at"), table_name="action_logs")
    op.drop_index(op.f("ix_action_logs_actor_type"), table_name="action_logs")
    op.drop_index(op.f("ix_action_logs_actor_name"), table_name="action_logs")
    op.drop_index(op.f("ix_action_logs_actor_id"), table_name="action_logs")
    op.drop_index(op.f("ix_action_logs_action"), table_name="action_logs")
    op.drop_table("action_logs")
