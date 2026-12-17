"""Ссылка-приглашение в чат учебной группы в MAX.

Хранится у самой группы, а не у беседы sender-service: беседа заводится только
там, где уже есть бот, а ссылка нужна раньше — её отправляют первокурснику сразу
после регистрации и подставляют в текст рассылки как `{chat_link}`.

Revision ID: 0022_study_group_chat_link
Revises: 0021_registration_invites
Create Date: 2026-08-23

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0022_study_group_chat_link"
down_revision = "0021_registration_invites"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "study_groups",
        sa.Column(
            "max_chat_link", sa.String(length=512), nullable=False, server_default=""
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("study_groups", "max_chat_link", schema=SCHEMA)
