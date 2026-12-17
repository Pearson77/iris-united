
from alembic import op
import sqlalchemy as sa

revision = "0001_users_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table(
        "roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False, server_default=""),
        sa.Column(
            "description", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column("level", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("code", name="uq_users_roles_code"),
        schema=SCHEMA,
    )
    op.create_index("ix_users_roles_code", "roles", ["code"], schema=SCHEMA)
    op.create_index("ix_users_roles_level", "roles", ["level"], schema=SCHEMA)

    op.create_table(
        "permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column(
            "description", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.UniqueConstraint("code", name="uq_users_permissions_code"),
        schema=SCHEMA,
    )
    op.create_index("ix_users_permissions_code", "permissions", ["code"], schema=SCHEMA)

    op.create_table(
        "role_permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "role_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "permission_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.permissions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "role_id", "permission_id", name="uq_role_permissions_role_permission"
        ),
        schema=SCHEMA,
    )

    op.create_table(
        "profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("surname", sa.String(length=255), nullable=False, server_default=""),
        sa.Column(
            "first_name", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "patronymic", sa.String(length=255), nullable=False, server_default=""
        ),
        sa.Column(
            "full_name", sa.String(length=512), nullable=False, server_default=""
        ),
        sa.Column("max_user_id", sa.BigInteger(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("max_user_id", name="uq_users_profiles_max_user_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_profiles_max_user_id", "profiles", ["max_user_id"], schema=SCHEMA
    )

    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("profile_id", name="uq_users_accounts_profile_id"),
        sa.UniqueConstraint("username", name="uq_users_accounts_username"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_accounts_username", "accounts", ["username"], schema=SCHEMA
    )

    op.create_table(
        "profile_roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "profile_id", "role_id", name="uq_profile_roles_profile_role"
        ),
        schema=SCHEMA,
    )

    op.create_table(
        "access_sessions",
        sa.Column("token", sa.String(length=128), primary_key=True),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )

    op.create_table(
        "refresh_sessions",
        sa.Column("token", sa.String(length=128), primary_key=True),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("refresh_sessions", schema=SCHEMA)
    op.drop_table("access_sessions", schema=SCHEMA)
    op.drop_table("profile_roles", schema=SCHEMA)
    op.drop_table("accounts", schema=SCHEMA)
    op.drop_table("profiles", schema=SCHEMA)
    op.drop_table("role_permissions", schema=SCHEMA)
    op.drop_table("permissions", schema=SCHEMA)
    op.drop_table("roles", schema=SCHEMA)
