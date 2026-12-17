"""Optional personal messenger deliveries alongside selected group chats."""
from alembic import op
import sqlalchemy as sa

revision = "20261014_group_multichannel"
down_revision = "20261014_email_channel"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("broadcasts", sa.Column("group_chat_personal_messages", sa.Boolean(),
                  nullable=False, server_default=sa.false()), schema="sender")


def downgrade():
    op.drop_column("broadcasts", "group_chat_personal_messages", schema="sender")
