"""Реквизиты распорядительного документа и распознавание нейросетью.

Номер и дата переезжают со служебной записки на распоряжение/приказ: колонки
`memo_number`/`memo_signed_on` переименовываются, у старых СЗ значения
остаются в строках историей. Плюс вид распорядительного документа,
подтверждение реквизитов человеком и сырой ответ нейросети.

Revision ID: 0003_events_document_recognition
Revises: 0002_events_is_fundamental
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_events_document_recognition"
down_revision = "0002_events_is_fundamental"
branch_labels = None
depends_on = None

SCHEMA = "events"
TABLE = "event_documents"


def upgrade() -> None:
    op.alter_column(TABLE, "memo_number", new_column_name="doc_number", schema=SCHEMA)
    op.alter_column(TABLE, "memo_signed_on", new_column_name="doc_date", schema=SCHEMA)

    op.add_column(
        TABLE,
        sa.Column("order_type", sa.String(16), nullable=False, server_default=""),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column(
            "requisites_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column("confirmed_by_name", sa.String(255), nullable=False, server_default=""),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column("recognition_status", sa.String(16), nullable=False, server_default=""),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column("recognition_json", sa.Text(), nullable=False, server_default=""),
        schema=SCHEMA,
    )

    # Распоряжения, загруженные до этой ревизии, были распоряжениями: приказов
    # в разделе не различали. Номера и даты у них нет — карточка попросит его
    # указать. Параметров нет, только литералы (см. asyncpg и типы).
    op.execute(
        f"UPDATE {SCHEMA}.{TABLE} SET order_type = 'directive' WHERE kind = 'order'"
    )


def downgrade() -> None:
    for column in (
        "recognition_json",
        "recognition_status",
        "confirmed_at",
        "confirmed_by_name",
        "requisites_confirmed",
        "order_type",
    ):
        op.drop_column(TABLE, column, schema=SCHEMA)
    op.alter_column(TABLE, "doc_date", new_column_name="memo_signed_on", schema=SCHEMA)
    op.alter_column(TABLE, "doc_number", new_column_name="memo_number", schema=SCHEMA)
