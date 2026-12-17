"""HR positions independent of authorization memberships."""
from alembic import op
import sqlalchemy as sa

revision = "0039_staff_appointments"
down_revision = "0038_contact_email_kind"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("staff_appointments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subdivision_id", sa.Integer(), sa.ForeignKey("users.subdivisions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.String(255), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_rows", sa.JSON(), nullable=False),
        sa.UniqueConstraint("profile_id", "subdivision_id", "position", name="uq_staff_appointment"), schema="users")
    op.create_index("ix_staff_appointments_unit_profile", "staff_appointments", ["subdivision_id", "profile_id"], schema="users")
    op.create_index("ix_users_staff_appointments_profile_id", "staff_appointments", ["profile_id"], schema="users")
    op.create_table("profile_aliases",
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("canonical_profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="RESTRICT"), nullable=False),
        sa.CheckConstraint("profile_id <> canonical_profile_id", name="ck_profile_alias_distinct"), schema="users")
    op.create_index("ix_users_profile_aliases_canonical_profile_id", "profile_aliases", ["canonical_profile_id"], schema="users")


def downgrade():
    op.drop_table("profile_aliases", schema="users")
    op.drop_table("staff_appointments", schema="users")
