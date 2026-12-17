"""Broadcast poll for «Инициативный студент» points."""
from alembic import op
import sqlalchemy as sa

revision = "20261020_broadcast_survey_points"
down_revision = "20261014_email_sent_groups"
branch_labels = None
depends_on = None


def upgrade():
    # NULL — обычная рассылка: все прежние рассылки баллов не приносят.
    op.add_column("broadcasts", sa.Column("survey_points", sa.Integer(), nullable=True), schema="sender")


def downgrade():
    op.drop_column("broadcasts", "survey_points", schema="sender")
