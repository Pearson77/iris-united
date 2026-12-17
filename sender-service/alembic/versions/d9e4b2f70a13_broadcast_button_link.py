"""broadcast_buttons.kind/url: кнопка-ссылка рядом с кнопкой-ответом

До сих пор кнопка рассылки была ровно одного вида — callback: нажатие возвращалось в
бота, записывалось как ответ и получало автоответ. Кнопка-ссылка ничего из этого не
делает: мессенджер сам открывает URL, боту не приходит ничего. Поэтому у неё пустой
`payload` (генерировать его некому и незачем), пустой `reply_text`, и её нажатия
принципиально не отслеживаются — это надо помнить, читая сводку ответов.

Все существующие кнопки — callback, поэтому server_default закрывает и backfill.

Revision ID: d9e4b2f70a13
Revises: c3e8b5a91d76
Create Date: 2026-08-08

"""

from alembic import op
import sqlalchemy as sa

revision = "d9e4b2f70a13"
down_revision = "c3e8b5a91d76"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.add_column(
        "broadcast_buttons",
        sa.Column(
            "kind", sa.String(length=20), nullable=False, server_default="callback"
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "broadcast_buttons",
        sa.Column("url", sa.String(length=1000), nullable=False, server_default=""),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("broadcast_buttons", "url", schema=SCHEMA)
    op.drop_column("broadcast_buttons", "kind", schema=SCHEMA)
