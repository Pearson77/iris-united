"""Store group mailing addresses and provenance notes."""
from alembic import op
import sqlalchemy as sa
revision = "0033_group_mailing_email"
down_revision = "0032_academic_office_head"
branch_labels = None
depends_on = None
def upgrade():
    op.add_column("study_groups", sa.Column("mailing_email", sa.String(254), server_default="", nullable=False), schema="users")
    op.add_column("study_groups", sa.Column("reference_notes", sa.Text(), server_default="", nullable=False), schema="users")
def downgrade():
    op.drop_column("study_groups", "reference_notes", schema="users")
    op.drop_column("study_groups", "mailing_email", schema="users")
