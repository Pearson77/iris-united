
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b3d7e2f1a9c4"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("broadcasts", sa.Column("recurrence_id", sa.Integer(), nullable=True))
    op.create_index(
        op.f("ix_broadcasts_recurrence_id"), "broadcasts", ["recurrence_id"]
    )

    op.create_table(
        "broadcast_recurrences",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("broadcast_id", sa.Integer(), nullable=False),
        sa.Column("frequency", sa.String(length=20), nullable=False),
        sa.Column("run_time", sa.String(length=5), nullable=False),
        sa.Column("days_of_week", sa.JSON(), nullable=False),
        sa.Column(
            "timezone",
            sa.String(length=64),
            nullable=False,
            server_default="Europe/Moscow",
        ),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_broadcast_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.ForeignKeyConstraint(
            ["broadcast_id"], ["broadcasts.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_broadcast_recurrences_broadcast_id"),
        "broadcast_recurrences",
        ["broadcast_id"],
    )
    op.create_index(
        op.f("ix_broadcast_recurrences_is_active"),
        "broadcast_recurrences",
        ["is_active"],
    )
    op.create_index(
        op.f("ix_broadcast_recurrences_next_run_at"),
        "broadcast_recurrences",
        ["next_run_at"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_broadcast_recurrences_next_run_at"), table_name="broadcast_recurrences"
    )
    op.drop_index(
        op.f("ix_broadcast_recurrences_is_active"), table_name="broadcast_recurrences"
    )
    op.drop_index(
        op.f("ix_broadcast_recurrences_broadcast_id"),
        table_name="broadcast_recurrences",
    )
    op.drop_table("broadcast_recurrences")

    op.drop_index(op.f("ix_broadcasts_recurrence_id"), table_name="broadcasts")
    op.drop_column("broadcasts", "recurrence_id")
