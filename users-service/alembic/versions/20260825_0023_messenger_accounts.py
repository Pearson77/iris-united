"""Снимки имён пользователей из мессенджеров.

Revision ID: 0023_messenger_accounts
Revises: 0022_study_group_chat_link
Create Date: 2026-08-25

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0023_messenger_accounts"
down_revision = "0022_study_group_chat_link"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.create_table(
        "messenger_accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("first_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("last_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("display_name", sa.String(length=512), server_default="", nullable=False),
        sa.Column("username", sa.String(length=255), server_default="", nullable=False),
        sa.CheckConstraint(
            "channel IN ('max', 'telegram')",
            name="ck_messenger_accounts_channel",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"], [f"{SCHEMA}.profiles.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "channel", "user_id", name="uq_messenger_accounts_identity"
        ),
        sa.UniqueConstraint(
            "profile_id", "channel", name="uq_messenger_accounts_profile_channel"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_messenger_accounts_profile_id",
        "messenger_accounts",
        ["profile_id"],
        unique=False,
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_messenger_accounts_profile_id",
        table_name="messenger_accounts",
        schema=SCHEMA,
    )
    op.drop_table("messenger_accounts", schema=SCHEMA)
