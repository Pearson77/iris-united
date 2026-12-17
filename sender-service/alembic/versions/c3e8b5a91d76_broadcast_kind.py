"""broadcasts.kind: массовая рассылка или личный диалог

Диалог («Написать через бота») хранится той же записью, что и рассылка: он проходит
через тот же резолвинг аудитории, план доставки и отправку, отличаясь только тем, что
адресован ровно одному человеку (одна цель типа `person`). Разделяет их этот столбец —
без него список «Рассылки» засорялся бы личными сообщениями, а вывести их отдельно
можно было бы только эвристикой «person + один получатель», которая ошибается на
старых рассылках такого же вида.

Все существующие записи — рассылки, поэтому server_default закрывает и backfill.

Revision ID: c3e8b5a91d76
Revises: f5a2c8d31e40
Create Date: 2026-08-05

"""

from alembic import op
import sqlalchemy as sa

revision = "c3e8b5a91d76"
down_revision = "f5a2c8d31e40"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.add_column(
        "broadcasts",
        sa.Column(
            "kind", sa.String(length=20), nullable=False, server_default="broadcast"
        ),
        schema=SCHEMA,
    )
    op.create_index("ix_broadcasts_kind", "broadcasts", ["kind"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_broadcasts_kind", table_name="broadcasts", schema=SCHEMA)
    op.drop_column("broadcasts", "kind", schema=SCHEMA)
