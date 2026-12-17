"""Одноразовые ссылки регистрации `/start=<токен>`.

Ссылка выдаётся администратором на конкретный профиль и гасится первым же `/start`
с этим токеном: бот привязывает аккаунт мессенджера, не спрашивая ФИО.

В таблице лежит SHA-256 токена, а не сам токен: дамп базы не должен превращаться в
пачку рабочих ссылок. Состояние («активна», «использована», «истекла», «отозвана»)
колонкой не хранится — оно выводится из `used_at`, `revoked_at` и `expires_at`,
иначе «активную» строку пришлось бы гасить по расписанию.

Revision ID: 0021_registration_invites
Revises: 0020_student_survey
Create Date: 2026-08-22

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0021_registration_invites"
down_revision = "0020_student_survey"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.create_table(
        "registration_invites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_channel", sa.String(16), nullable=False, server_default=""),
        sa.Column("used_user_id", sa.BigInteger(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_registration_invites_profile_created",
        "registration_invites",
        ["profile_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_registration_invites_created",
        "registration_invites",
        ["created_at"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_registration_invites_created",
        table_name="registration_invites",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_registration_invites_profile_created",
        table_name="registration_invites",
        schema=SCHEMA,
    )
    op.drop_table("registration_invites", schema=SCHEMA)
