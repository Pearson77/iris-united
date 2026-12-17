
from alembic import op
import sqlalchemy as sa

revision = "0001_files_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "files"


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table(
        "stored_files",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column(
            "original_filename",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "content_type",
            sa.String(length=255),
            nullable=False,
            server_default="application/octet-stream",
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "checksum_sha256", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "category", sa.String(length=32), nullable=False, server_default="general"
        ),
        sa.Column(
            "owner_service", sa.String(length=32), nullable=False, server_default=""
        ),
        sa.Column("owner_profile_id", sa.Integer(), nullable=True),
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
        "ix_files_stored_files_object_key",
        "stored_files",
        ["object_key"],
        unique=True,
        schema=SCHEMA,
    )
    op.create_index(
        "ix_files_stored_files_category", "stored_files", ["category"], schema=SCHEMA
    )
    op.create_index(
        "ix_files_stored_files_owner_profile_id",
        "stored_files",
        ["owner_profile_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_files_stored_files_created_at",
        "stored_files",
        ["created_at"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("stored_files", schema=SCHEMA)
