"""Persist work/personal email classification, including students' EDU mail."""
from alembic import op
import sqlalchemy as sa

revision = "0038_contact_email_kind"
down_revision = "0037_mailing_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("contacts", sa.Column("email_kind", sa.String(16), sa.Computed(
        """CASE WHEN type = 'email' THEN
        CASE WHEN lower(trim(value)) LIKE '%@mirea.ru'
               OR lower(trim(value)) LIKE '%@edu.mirea.ru'
             THEN 'work' ELSE 'personal' END ELSE NULL END""", persisted=True)), schema="users")


def downgrade():
    op.drop_column("contacts", "email_kind", schema="users")
