"""Durable immutable binding for explicitly zero-point historical imports."""
from alembic import op
import sqlalchemy as sa
revision = '0002_event_import_tariffs'
down_revision = '0001_proactive_initial'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('event_import_tariffs',
        sa.Column('event_id', sa.Integer(), nullable=False),
        sa.Column('source_fingerprint', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['event_id'], ['proactive.tracked_events.event_id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('event_id'), schema='proactive')

def downgrade():
    op.drop_table('event_import_tariffs', schema='proactive')
