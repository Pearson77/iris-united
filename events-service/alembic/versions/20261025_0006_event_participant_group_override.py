"""Nullable event-local participant group override; original source columns preserved."""
from alembic import op
import sqlalchemy as sa
revision = '0006_participant_group_override'
down_revision = '0005_event_depts_templates'
branch_labels = None
depends_on = None

def _bounded_ddl():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("SET LOCAL lock_timeout = '3s'")
        op.execute("SET LOCAL statement_timeout = '20s'")


def upgrade():
    _bounded_ddl()
    op.add_column('event_participants',sa.Column('group_override_json',sa.Text(),nullable=True),schema='events')

def downgrade():
    _bounded_ddl()
    op.drop_column('event_participants','group_override_json',schema='events')
