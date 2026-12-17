"""Broadcast-only suppression and verified educational associations.

No user record, login status or role is deleted/disabled. Source decisions are
loaded separately after an exact-ID dry run; the schema migration invents none.
"""
from alembic import op
import sqlalchemy as sa

revision = "0036_broadcast_policy"
down_revision = "0035_proactive_permissions"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("profiles", "study_groups"):
        op.add_column(table, sa.Column("broadcast_suppressed", sa.Boolean(), nullable=False, server_default=sa.false()), schema="users")
        op.add_column(table, sa.Column("broadcast_suppression_reason", sa.String(255), nullable=False, server_default=""), schema="users")
    op.add_column("profiles", sa.Column("broadcast_education_allowed", sa.Boolean(), nullable=True), schema="users")
    op.add_column("study_groups", sa.Column("broadcast_roster_verified", sa.Boolean(), nullable=False, server_default=sa.false()), schema="users")
    op.add_column("study_groups", sa.Column("mailing_verified_fingerprint", sa.String(64), nullable=False, server_default=""), schema="users")
    op.create_table("broadcast_enrollments",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("study_group_id", sa.Integer(), sa.ForeignKey("users.study_groups.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_sha256", sa.String(64), nullable=False), schema="users")


def downgrade():
    op.drop_table("broadcast_enrollments", schema="users")
    op.drop_column("study_groups", "mailing_verified_fingerprint", schema="users")
    op.drop_column("study_groups", "broadcast_roster_verified", schema="users")
    op.drop_column("profiles", "broadcast_education_allowed", schema="users")
    for table in ("profiles", "study_groups"):
        op.drop_column(table, "broadcast_suppression_reason", schema="users")
        op.drop_column(table, "broadcast_suppressed", schema="users")
