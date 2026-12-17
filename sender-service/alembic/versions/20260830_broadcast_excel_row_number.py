"""Track the source Excel row for duplicate-mode personal broadcast recipients.

The Excel-import branch of a personal ("В личные сообщения") broadcast can now
send one message per spreadsheet row instead of collapsing repeated names to a
single profile. `broadcast_targets` gains a nullable `source_row_number` and
its old one-row-per-profile uniqueness is split into two partial indexes: rows
without a source row keep the original "one target per profile" rule, rows
with one are unique per (profile, row). `broadcast_delivery_plan` and
`broadcast_log` gain the same column for idempotent plan rebuilds and an
auditable delivery journal, without duplicating personal data into the log.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20260830_row_number"
down_revision = "20260829_log_target_bigint"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def _has_column(inspector: sa.Inspector, table: str, column: str) -> bool:
    return any(
        item["name"] == column for item in inspector.get_columns(table, schema=SCHEMA)
    )


def _has_constraint(inspector: sa.Inspector, table: str, name: str) -> bool:
    return any(
        item["name"] == name
        for item in inspector.get_unique_constraints(table, schema=SCHEMA)
    )


def _has_index(inspector: sa.Inspector, table: str, name: str) -> bool:
    return any(
        item["name"] == name for item in inspector.get_indexes(table, schema=SCHEMA)
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # Каждый шаг сверяется с живой схемой. История этой базы уже теряла файл
    # миграции (см. `20260826_duplicate_rows`), и часть этих объектов могла быть
    # создана вручную или потерянным ревизионным файлом. Безусловный `add_column`
    # на такой базе роняет контейнер миграций, а вместе с ним — весь выкат
    # sender-service: сервис поднимается только после успешного `migrate`.
    inspector = sa.inspect(bind)
    for table in ("broadcast_targets", "broadcast_delivery_plan", "broadcast_log"):
        if not _has_column(inspector, table, "source_row_number"):
            op.add_column(
                table,
                sa.Column("source_row_number", sa.Integer(), nullable=True),
                schema=SCHEMA,
            )

    inspector = sa.inspect(bind)
    if _has_constraint(inspector, "broadcast_targets", "uq_broadcast_target"):
        op.drop_constraint(
            "uq_broadcast_target", "broadcast_targets", schema=SCHEMA, type_="unique"
        )
    if not _has_index(inspector, "broadcast_targets", "uq_broadcast_target_no_row"):
        op.create_index(
            "uq_broadcast_target_no_row",
            "broadcast_targets",
            ["broadcast_id", "target_type", "target_id"],
            unique=True,
            schema=SCHEMA,
            postgresql_where=sa.text("source_row_number IS NULL"),
        )
    if not _has_index(inspector, "broadcast_targets", "uq_broadcast_target_with_row"):
        op.create_index(
            "uq_broadcast_target_with_row",
            "broadcast_targets",
            ["broadcast_id", "target_type", "target_id", "source_row_number"],
            unique=True,
            schema=SCHEMA,
            postgresql_where=sa.text("source_row_number IS NOT NULL"),
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    # Откат восстанавливает старое правило «одна строка на профиль». Строки
    # режима повторов (source_row_number IS NOT NULL) ему не подчиняются по
    # смыслу — они и есть отменяемая функциональность, поэтому лишние берём
    # per (broadcast_id, target_type, target_id) и оставляем только первую.
    op.execute(
        f"""
        DELETE FROM {SCHEMA}.broadcast_targets duplicate
        USING {SCHEMA}.broadcast_targets original
        WHERE duplicate.source_row_number IS NOT NULL
          AND duplicate.broadcast_id = original.broadcast_id
          AND duplicate.target_type = original.target_type
          AND duplicate.target_id = original.target_id
          AND duplicate.id > original.id
        """
    )
    op.execute(
        f"UPDATE {SCHEMA}.broadcast_targets SET source_row_number = NULL"
    )

    op.drop_index(
        "uq_broadcast_target_with_row", table_name="broadcast_targets", schema=SCHEMA
    )
    op.drop_index(
        "uq_broadcast_target_no_row", table_name="broadcast_targets", schema=SCHEMA
    )
    op.create_unique_constraint(
        "uq_broadcast_target",
        "broadcast_targets",
        ["broadcast_id", "target_type", "target_id"],
        schema=SCHEMA,
    )

    op.drop_column("broadcast_log", "source_row_number", schema=SCHEMA)
    op.drop_column("broadcast_delivery_plan", "source_row_number", schema=SCHEMA)
    op.drop_column("broadcast_targets", "source_row_number", schema=SCHEMA)
