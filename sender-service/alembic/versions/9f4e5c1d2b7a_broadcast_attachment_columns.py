
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9f4e5c1d2b7a"
down_revision = "574c93033621"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "broadcasts", sa.Column("attachment_type", sa.String(length=20), nullable=True)
    )
    op.add_column(
        "broadcasts",
        sa.Column("attachment_object_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "broadcasts",
        sa.Column("attachment_filename", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "broadcasts",
        sa.Column("attachment_content_type", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "broadcasts", sa.Column("attachment_size", sa.Integer(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("broadcasts", "attachment_size")
    op.drop_column("broadcasts", "attachment_content_type")
    op.drop_column("broadcasts", "attachment_filename")
    op.drop_column("broadcasts", "attachment_object_key")
    op.drop_column("broadcasts", "attachment_type")
