"""Approved secondary messenger reader identities, disabled by default."""
from alembic import op
import sqlalchemy as sa

revision = "0043_secondary_bindings"
down_revision = "0042_staff_role_folders"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("approved_secondary_messenger_bindings",
        sa.Column("owner_profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("channel", sa.String(16), primary_key=True),
        sa.Column("canonical_profile_id", sa.Integer(), sa.ForeignKey("users.profiles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("owner_fingerprint", sa.String(64), nullable=False),
        sa.Column("canonical_fingerprint", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("approval_reference", sa.String(255), nullable=False),
        sa.CheckConstraint("owner_profile_id <> canonical_profile_id", name="ck_secondary_binding_distinct"),
        sa.CheckConstraint("channel IN ('max', 'telegram')", name="ck_secondary_binding_channel"), schema="users")
    op.create_index("ix_secondary_binding_canonical",
        "approved_secondary_messenger_bindings", ["canonical_profile_id"], schema="users")
    # Database-level revocation also covers raw SQL/admin imports and change-back.
    op.execute("""CREATE FUNCTION users.revoke_secondary_messenger_bindings() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      UPDATE users.approved_secondary_messenger_bindings SET enabled=false
      WHERE (owner_profile_id=NEW.id OR canonical_profile_id=NEW.id)
        AND ((channel='max' AND NEW.max_user_id IS DISTINCT FROM OLD.max_user_id)
          OR (channel='telegram' AND NEW.telegram_user_id IS DISTINCT FROM OLD.telegram_user_id)
          OR (canonical_profile_id=NEW.id AND NEW.is_active=false));
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER revoke_secondary_messenger_bindings
      AFTER UPDATE OF max_user_id,telegram_user_id,is_active ON users.profiles
      FOR EACH ROW EXECUTE FUNCTION users.revoke_secondary_messenger_bindings()""")


def downgrade():
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE users.approved_secondary_messenger_bindings IN ACCESS EXCLUSIVE MODE"))
    if connection.execute(sa.text("SELECT count(*) FROM users.approved_secondary_messenger_bindings")).scalar_one():
        raise RuntimeError("Refuse downgrade of populated approved secondary bindings")
    op.execute("DROP TRIGGER revoke_secondary_messenger_bindings ON users.profiles")
    op.execute("DROP FUNCTION users.revoke_secondary_messenger_bindings()")
    op.drop_table("approved_secondary_messenger_bindings", schema="users")
