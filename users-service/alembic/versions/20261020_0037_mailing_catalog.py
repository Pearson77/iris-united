"""Immutable expected/observed portal catalog versions, separate from contacts."""
from alembic import op
import sqlalchemy as sa

revision = "0037_mailing_catalog"
down_revision = "0036_broadcast_policy"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("broadcast_email_ownership",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("email", sa.String(254), primary_key=True),
        sa.Column("proof_sha256", sa.String(64), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False), schema="users")
    op.create_table("data_import_audits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), schema="users")
    op.add_column("subdivisions", sa.Column("mailing_email", sa.String(254), nullable=False, server_default=""), schema="users")
    op.add_column("study_groups", sa.Column("subdivision_id", sa.Integer(), sa.ForeignKey("users.subdivisions.id", ondelete="SET NULL"), nullable=True), schema="users")
    op.create_index("ix_users_study_groups_subdivision_id", "study_groups", ["subdivision_id"], schema="users")
    op.create_table("mailing_catalog_versions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("observation", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), schema="users")
    op.create_table("mailing_catalog_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_id", sa.String(64), sa.ForeignKey("users.mailing_catalog_versions.id"), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_mailing_catalog_singleton"), schema="users")


def downgrade():
    op.drop_table("broadcast_email_ownership", schema="users")
    op.drop_table("data_import_audits", schema="users")
    op.drop_index("ix_users_study_groups_subdivision_id", table_name="study_groups", schema="users")
    op.drop_column("study_groups", "subdivision_id", schema="users")
    op.drop_column("subdivisions", "mailing_email", schema="users")
    op.drop_table("mailing_catalog_state", schema="users")
    op.drop_table("mailing_catalog_versions", schema="users")
