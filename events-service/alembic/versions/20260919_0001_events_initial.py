"""Начальная схема раздела «Мероприятия».

Revision ID: 0001_events_initial
Revises:
"""

from alembic import op
import sqlalchemy as sa

revision = "0001_events_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "events"


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table(
        "events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("subdivision_id", sa.Integer(), nullable=True),
        sa.Column(
            "subdivision_name", sa.String(length=512), nullable=False, server_default=""
        ),
        sa.Column("direction", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("level", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("period_text", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("planned_from", sa.Date(), nullable=True),
        sa.Column("planned_to", sa.Date(), nullable=True),
        sa.Column("target_headcount", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "industrial_partner", sa.String(length=512), nullable=False, server_default=""
        ),
        sa.Column("venue", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("responsible_profile_id", sa.Integer(), nullable=True),
        sa.Column(
            "responsible_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("academic_year", sa.String(length=9), nullable=False, server_default=""),
        sa.Column("held_on", sa.Date(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="planned"
        ),
        sa.Column(
            "cancel_reason", sa.String(length=512), nullable=False, server_default=""
        ),
        sa.Column("news_url", sa.String(length=1024), nullable=False, server_default=""),
        sa.Column(
            "cloud_folder_path", sa.String(length=1024), nullable=False, server_default=""
        ),
        sa.Column(
            "cloud_folder_url", sa.String(length=1024), nullable=False, server_default=""
        ),
        sa.Column("review_status", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("review_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("reviewed_by_profile_id", sa.Integer(), nullable=True),
        sa.Column(
            "reviewed_by_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_profile_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_events_subdivision_id", "events", ["subdivision_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_events_events_responsible_profile_id",
        "events",
        ["responsible_profile_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_events_academic_year", "events", ["academic_year"], schema=SCHEMA
    )
    op.create_index(
        "ix_events_subdivision_year",
        "events",
        ["subdivision_id", "academic_year", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_status_held", "events", ["status", "held_on"], schema=SCHEMA
    )
    op.create_index(
        "ix_events_year_status", "events", ["academic_year", "status"], schema=SCHEMA
    )
    op.create_index(
        "ix_events_review", "events", ["review_status", "academic_year"], schema=SCHEMA
    )

    op.create_table(
        "event_participants",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("full_name", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("study_group_id", sa.Integer(), nullable=True),
        sa.Column(
            "study_group_title", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "match_status", sa.String(length=16), nullable=False, server_default="not_found"
        ),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="import"),
        sa.Column("row_number", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["event_id"], [f"{SCHEMA}.events.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("event_id", "profile_id", name="uq_event_participant_profile"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_event_participants_event_id",
        "event_participants",
        ["event_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_event_participants_profile", "event_participants", ["profile_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_event_participants_group",
        "event_participants",
        ["study_group_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_event_participants_match",
        "event_participants",
        ["event_id", "match_status"],
        schema=SCHEMA,
    )

    op.create_table(
        "event_documents",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="other"),
        sa.Column("file_id", sa.BigInteger(), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("content_type", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cloud_url", sa.String(length=1024), nullable=False, server_default=""),
        sa.Column("memo_number", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("memo_signed_on", sa.Date(), nullable=True),
        sa.Column("uploaded_by_profile_id", sa.Integer(), nullable=True),
        sa.Column(
            "uploaded_by_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["event_id"], [f"{SCHEMA}.events.id"], ondelete="CASCADE"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_event_documents_event_id",
        "event_documents",
        ["event_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_event_documents_kind",
        "event_documents",
        ["event_id", "kind", "uploaded_at"],
        schema=SCHEMA,
    )

    op.create_table(
        "plan_imports",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("academic_year", sa.String(length=9), nullable=False, server_default=""),
        sa.Column("file_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column(
            "dry_run", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("rows_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("issues_json", sa.Text(), nullable=False, server_default=""),
        sa.Column("actor_profile_id", sa.Integer(), nullable=True),
        sa.Column("actor_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("plan_imports", schema=SCHEMA)
    op.drop_table("event_documents", schema=SCHEMA)
    op.drop_table("event_participants", schema=SCHEMA)
    op.drop_table("events", schema=SCHEMA)
