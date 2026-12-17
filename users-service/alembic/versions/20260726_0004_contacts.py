
from alembic import op
import sqlalchemy as sa

revision = "0004_contacts"
down_revision = "0003_direction_code"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.create_table(
        "contacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("type", sa.String(length=32), nullable=False, server_default="email"),
        sa.Column("value", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=SCHEMA,
    )

    op.create_table(
        "profile_contacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "contact_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.contacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "profile_id", "contact_id", name="uq_profile_contacts_profile_contact"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_users_profile_contacts_profile_id",
        "profile_contacts",
        ["profile_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_users_profile_contacts_profile_id",
        table_name="profile_contacts",
        schema=SCHEMA,
    )
    op.drop_table("profile_contacts", schema=SCHEMA)
    op.drop_table("contacts", schema=SCHEMA)
