
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_logs_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "logs"


def _jsonb() -> sa.types.TypeEngine:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table(
        "raw_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("level", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("logger", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("exc_text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "extra_json",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_raw_logs_created_at", "raw_logs", ["created_at"], schema=SCHEMA
    )
    op.create_index("ix_logs_raw_logs_service", "raw_logs", ["service"], schema=SCHEMA)
    op.create_index("ix_logs_raw_logs_level", "raw_logs", ["level"], schema=SCHEMA)

    op.create_table(
        "action_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service", sa.String(length=32), nullable=False, server_default=""),
        sa.Column(
            "actor_type", sa.String(length=32), nullable=False, server_default=""
        ),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column(
            "actor_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("action", sa.String(length=120), nullable=False, server_default=""),
        sa.Column(
            "entity_type", sa.String(length=120), nullable=False, server_default=""
        ),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "details_json",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_action_logs_created_at", "action_logs", ["created_at"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_service", "action_logs", ["service"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_actor_type", "action_logs", ["actor_type"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_actor_id", "action_logs", ["actor_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_actor_name", "action_logs", ["actor_name"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_action", "action_logs", ["action"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_entity_type", "action_logs", ["entity_type"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_action_logs_entity_id", "action_logs", ["entity_id"], schema=SCHEMA
    )

    op.create_table(
        "webhook_events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service", sa.String(length=32), nullable=False, server_default=""),
        sa.Column(
            "update_type", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "update_key", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "signature_valid", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("chat_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "raw_json", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_webhook_events_received_at",
        "webhook_events",
        ["received_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_webhook_events_service", "webhook_events", ["service"], schema=SCHEMA
    )
    op.create_index(
        "ix_logs_webhook_events_update_type",
        "webhook_events",
        ["update_type"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_webhook_events_update_key",
        "webhook_events",
        ["update_key"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_logs_webhook_events_user_id", "webhook_events", ["user_id"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_table("webhook_events", schema=SCHEMA)
    op.drop_table("action_logs", schema=SCHEMA)
    op.drop_table("raw_logs", schema=SCHEMA)
