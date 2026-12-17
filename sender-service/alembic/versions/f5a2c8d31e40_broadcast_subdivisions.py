"""Добавляет связь M:N между рассылками и подразделениями.

Записи без определяемого подразделения остаются доступны только автору и
системному администратору.

Revision ID: f5a2c8d31e40
Revises: b8c4d0e1f7a2
Create Date: 2026-08-05

"""

from alembic import op
import sqlalchemy as sa

revision = "f5a2c8d31e40"
down_revision = "b8c4d0e1f7a2"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.create_table(
        "broadcast_subdivisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "broadcast_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.broadcasts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("subdivision_id", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "broadcast_id", "subdivision_id", name="uq_broadcast_subdivision"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcast_subdivisions_broadcast_id",
        "broadcast_subdivisions",
        ["broadcast_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_broadcast_subdivisions_subdivision_id",
        "broadcast_subdivisions",
        ["subdivision_id"],
        schema=SCHEMA,
    )

    connection = op.get_bind()
    # 1. the author's snapshotted кафедра.
    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.broadcast_subdivisions (broadcast_id, subdivision_id)
            SELECT id, author_subdivision_id
            FROM {SCHEMA}.broadcasts
            WHERE author_subdivision_id IS NOT NULL
            ON CONFLICT DO NOTHING
            """
        )
    )
    # 2. every кафедра the broadcast explicitly addressed.
    connection.execute(
        sa.text(
            f"""
            INSERT INTO {SCHEMA}.broadcast_subdivisions (broadcast_id, subdivision_id)
            SELECT DISTINCT broadcast_id, target_id
            FROM {SCHEMA}.broadcast_targets
            WHERE target_type = 'department'
            ON CONFLICT DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_broadcast_subdivisions_subdivision_id",
        table_name="broadcast_subdivisions",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_broadcast_subdivisions_broadcast_id",
        table_name="broadcast_subdivisions",
        schema=SCHEMA,
    )
    op.drop_table("broadcast_subdivisions", schema=SCHEMA)
