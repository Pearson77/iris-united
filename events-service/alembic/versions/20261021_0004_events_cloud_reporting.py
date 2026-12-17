"""Event cloud folders, report document titles, durable integration jobs."""
from alembic import op
import sqlalchemy as sa

revision = '0004_events_cloud_reporting'
down_revision = '0003_events_document_recognition'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('events', sa.Column('subdivision_short_name', sa.String(64), nullable=False, server_default=''), schema='events')
    op.add_column('event_documents', sa.Column('doc_title', sa.Text(), nullable=False, server_default=''), schema='events')
    op.create_table('integration_jobs',
        sa.Column('id',sa.BigInteger(),primary_key=True),
        sa.Column('event_id',sa.BigInteger(),nullable=False),
        sa.Column('payload_json',sa.Text(),nullable=False),
        sa.Column('attempts',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('next_attempt_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('done_at',sa.DateTime(timezone=True)),
        sa.Column('last_error',sa.Text(),nullable=False,server_default=''),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),schema='events')
    op.create_index('ix_events_integration_jobs_event_id','integration_jobs',['event_id'],schema='events')

def downgrade():
    op.drop_table('integration_jobs',schema='events')
    op.drop_column('event_documents','doc_title',schema='events')
    op.drop_column('events','subdivision_short_name',schema='events')
