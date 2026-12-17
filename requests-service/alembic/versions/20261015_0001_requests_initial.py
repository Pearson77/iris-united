"""Начальная схема раздела «Заявки».

Revision ID: 0001_requests_initial
Revises:
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_requests_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "requests"


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table(
        "requests",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("author_profile_id", sa.Integer(), nullable=False),
        sa.Column("author_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column(
            "author_kind", sa.String(length=16), nullable=False, server_default="employee"
        ),
        sa.Column("result_url", sa.String(length=1000), nullable=False, server_default=""),
        sa.Column("resolution_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("assignee_profile_id", sa.Integer(), nullable=True),
        sa.Column("assignee_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.create_index("ix_requests_type", "requests", ["type"], schema=SCHEMA)
    op.create_index(
        "ix_requests_author_created",
        "requests",
        ["author_profile_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_requests_status_created", "requests", ["status", "created_at"], schema=SCHEMA
    )

    op.create_table(
        "request_attachments",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "request_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_request_attachments_request_id",
        "request_attachments",
        ["request_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "request_status_changes",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "request_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("actor_profile_id", sa.Integer(), nullable=True),
        sa.Column("actor_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_request_status_changes_request_id",
        "request_status_changes",
        ["request_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("request_status_changes", schema=SCHEMA)
    op.drop_table("request_attachments", schema=SCHEMA)
    op.drop_table("requests", schema=SCHEMA)
