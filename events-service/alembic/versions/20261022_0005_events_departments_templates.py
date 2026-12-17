"""Multiple organizing departments and separate generated examples."""
from alembic import op
import sqlalchemy as sa
revision = '0005_event_depts_templates'
down_revision = '0004_events_cloud_reporting'
branch_labels = None
depends_on = None
def upgrade():
    op.add_column('events', sa.Column('templates_json', sa.Text(), nullable=False, server_default='{}'), schema='events')
    op.create_table('event_subdivisions',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('event_id', sa.BigInteger(), sa.ForeignKey('events.events.id', ondelete='CASCADE'), nullable=False),
        sa.Column('subdivision_id', sa.Integer(), nullable=False),
        sa.Column('education_profile_id', sa.Integer(), nullable=True, index=True),
        sa.Column('accompanying_profile_id', sa.Integer(), nullable=True, index=True),
        sa.Column('name', sa.String(512), nullable=False, server_default=''),
        sa.Column('short_name', sa.String(64), nullable=False, server_default=''),
        sa.UniqueConstraint('event_id','subdivision_id',name='uq_event_subdivision'), schema='events')
    op.create_index('ix_events_event_subdivisions_event_id','event_subdivisions',['event_id'],schema='events')
    op.create_index('ix_events_event_subdivisions_subdivision_id','event_subdivisions',['subdivision_id'],schema='events')
    op.execute("INSERT INTO events.event_subdivisions(event_id,subdivision_id,name,short_name) SELECT id,subdivision_id,subdivision_name,subdivision_short_name FROM events.events WHERE subdivision_id IS NOT NULL")
def downgrade():
    op.drop_table('event_subdivisions',schema='events')
    op.drop_column('events','templates_json',schema='events')
