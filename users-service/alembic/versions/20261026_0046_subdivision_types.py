"""Classify base departments and laboratories by their existing names."""

import re

import sqlalchemy as sa
from alembic import op

revision = "0046_subdivision_types"
down_revision = "0045_merge_science"
branch_labels = None
depends_on = None


def upgrade():
    subdivisions = sa.table(
        "subdivisions",
        sa.column("id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("type", sa.String),
        sa.column("updated_at", sa.DateTime),
        schema="users",
    )
    connection = op.get_bind()
    for row in connection.execute(sa.select(subdivisions.c.id, subdivisions.c.name)):
        name = row.name.casefold()
        if re.search(r"\bбазов\w*\s+кафедр\w*", name):
            kind = "base_department"
        elif "лаборатор" in name:
            kind = "laboratory"
        else:
            continue
        connection.execute(
            subdivisions.update()
            .where(subdivisions.c.id == row.id, subdivisions.c.type != kind)
            .values(type=kind, updated_at=sa.func.now())
        )


def downgrade():
    op.execute(
        sa.text(
            "UPDATE users.subdivisions SET type = 'department', updated_at = CURRENT_TIMESTAMP "
            "WHERE type = 'base_department'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE users.subdivisions SET type = 'unit', updated_at = CURRENT_TIMESTAMP "
            "WHERE type = 'laboratory'"
        )
    )
