
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f2b6c1d9a4e3"
down_revision: Union[str, Sequence[str], None] = ("e1c3a97b4d5f", "c7d9f8e2a0a1")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "broadcasts", sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "broadcasts",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "broadcasts", sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "broadcasts",
        sa.Column("dispatch_task_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "broadcasts",
        sa.Column("dispatch_error", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index(
        op.f("ix_broadcasts_dispatch_task_id"), "broadcasts", ["dispatch_task_id"]
    )

    op.create_table(
        "broadcast_delivery_plan",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("broadcast_id", sa.Integer(), nullable=False),
        sa.Column("recipient_key", sa.String(length=160), nullable=False),
        sa.Column("recipient_type", sa.String(length=40), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column(
            "recipient_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "recipient_address",
            sa.String(length=120),
            nullable=False,
            server_default="",
        ),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column(
            "status", sa.String(length=40), nullable=False, server_default="planned"
        ),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("max_message_id", sa.String(length=255), nullable=True),
        sa.Column("planned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["broadcast_id"], ["broadcasts.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_broadcast_delivery_plan_broadcast_id"),
        "broadcast_delivery_plan",
        ["broadcast_id"],
    )
    op.create_index(
        op.f("ix_broadcast_delivery_plan_conversation_id"),
        "broadcast_delivery_plan",
        ["conversation_id"],
    )
    op.create_index(
        op.f("ix_broadcast_delivery_plan_employee_id"),
        "broadcast_delivery_plan",
        ["employee_id"],
    )
    op.create_index(
        op.f("ix_broadcast_delivery_plan_max_message_id"),
        "broadcast_delivery_plan",
        ["max_message_id"],
    )
    op.create_index(
        op.f("ix_broadcast_delivery_plan_recipient_key"),
        "broadcast_delivery_plan",
        ["recipient_key"],
    )
    op.create_index(
        op.f("ix_broadcast_delivery_plan_status"), "broadcast_delivery_plan", ["status"]
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_broadcast_delivery_plan_status"), table_name="broadcast_delivery_plan"
    )
    op.drop_index(
        op.f("ix_broadcast_delivery_plan_recipient_key"),
        table_name="broadcast_delivery_plan",
    )
    op.drop_index(
        op.f("ix_broadcast_delivery_plan_max_message_id"),
        table_name="broadcast_delivery_plan",
    )
    op.drop_index(
        op.f("ix_broadcast_delivery_plan_employee_id"),
        table_name="broadcast_delivery_plan",
    )
    op.drop_index(
        op.f("ix_broadcast_delivery_plan_conversation_id"),
        table_name="broadcast_delivery_plan",
    )
    op.drop_index(
        op.f("ix_broadcast_delivery_plan_broadcast_id"),
        table_name="broadcast_delivery_plan",
    )
    op.drop_table("broadcast_delivery_plan")

    op.drop_index(op.f("ix_broadcasts_dispatch_task_id"), table_name="broadcasts")
    op.drop_column("broadcasts", "dispatch_error")
    op.drop_column("broadcasts", "dispatch_task_id")
    op.drop_column("broadcasts", "failed_at")
    op.drop_column("broadcasts", "cancelled_at")
    op.drop_column("broadcasts", "queued_at")
