
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "d4a1f7b9c2e0"
down_revision = "b3d7e2f1a9c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- broadcasts: author identity + кафедра snapshot (for "Все рассылки" filters) ---
    op.add_column("broadcasts", sa.Column("created_by_id", sa.Integer(), nullable=True))
    op.add_column(
        "broadcasts", sa.Column("author_subdivision_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "broadcasts",
        sa.Column(
            "author_subdivision_name",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
    )
    op.create_index("ix_broadcasts_created_by_id", "broadcasts", ["created_by_id"])
    op.create_index(
        "ix_broadcasts_author_subdivision_id", "broadcasts", ["author_subdivision_id"]
    )

    op.add_column(
        "broadcast_recurrences", sa.Column("created_by_id", sa.Integer(), nullable=True)
    )
    op.create_index(
        "ix_broadcast_recurrences_created_by_id",
        "broadcast_recurrences",
        ["created_by_id"],
    )

    op.add_column(
        "broadcast_delivery_plan",
        sa.Column("recipient_profile_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "broadcast_delivery_plan",
        sa.Column("recipient_max_user_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "broadcast_delivery_plan", sa.Column("recipient_meta", sa.JSON(), nullable=True)
    )
    op.create_index(
        "ix_broadcast_delivery_plan_recipient_profile_id",
        "broadcast_delivery_plan",
        ["recipient_profile_id"],
    )

    op.add_column(
        "broadcast_log", sa.Column("recipient_profile_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "broadcast_log",
        sa.Column("recipient_max_user_id", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "ix_broadcast_log_recipient_profile_id",
        "broadcast_log",
        ["recipient_profile_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_broadcast_log_recipient_profile_id", table_name="broadcast_log")
    op.drop_column("broadcast_log", "recipient_max_user_id")
    op.drop_column("broadcast_log", "recipient_profile_id")

    op.drop_index(
        "ix_broadcast_delivery_plan_recipient_profile_id",
        table_name="broadcast_delivery_plan",
    )
    op.drop_column("broadcast_delivery_plan", "recipient_meta")
    op.drop_column("broadcast_delivery_plan", "recipient_max_user_id")
    op.drop_column("broadcast_delivery_plan", "recipient_profile_id")

    op.drop_index(
        "ix_broadcast_recurrences_created_by_id", table_name="broadcast_recurrences"
    )
    op.drop_column("broadcast_recurrences", "created_by_id")

    op.drop_index("ix_broadcasts_author_subdivision_id", table_name="broadcasts")
    op.drop_index("ix_broadcasts_created_by_id", table_name="broadcasts")
    op.drop_column("broadcasts", "author_subdivision_name")
    op.drop_column("broadcasts", "author_subdivision_id")
    op.drop_column("broadcasts", "created_by_id")
