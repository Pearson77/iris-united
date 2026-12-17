"""Начальная схема раздела «Инициативный студент».

Revision ID: 0001_proactive_initial
Revises:
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_proactive_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "proactive"


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table('achievement_categories',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('default_points', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('sort', sa.Integer(), server_default='0', nullable=False),
    sa.PrimaryKeyConstraint('id'),
    schema=SCHEMA
    )
    op.create_table('activity_levels',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('min_points', sa.Integer(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.PrimaryKeyConstraint('id'),
    schema=SCHEMA
    )
    op.create_table('prizes',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('price', sa.Integer(), nullable=False),
    sa.Column('stock', sa.Integer(), nullable=True),
    sa.Column('image_file_id', sa.BigInteger(), nullable=True),
    sa.Column('image_content_type', sa.String(length=255), server_default='', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('sort', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    schema=SCHEMA
    )
    op.create_table('semesters',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('starts_on', sa.Date(), nullable=False),
    sa.Column('ends_on', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    schema=SCHEMA
    )
    op.create_index('uq_semesters_single_active', 'semesters', ['status'], unique=True, schema=SCHEMA, postgresql_where=sa.text("status = 'active'"))
    op.create_table('settings',
    sa.Column('key', sa.String(length=64), nullable=False),
    sa.Column('value', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('key'),
    schema=SCHEMA
    )
    op.create_table('achievements',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('semester_id', sa.BigInteger(), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('full_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('study_group_id', sa.Integer(), nullable=True),
    sa.Column('study_group_title', sa.String(length=255), server_default='', nullable=False),
    sa.Column('category_id', sa.BigInteger(), nullable=True),
    sa.Column('category_title', sa.String(length=200), server_default='', nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('activity_date', sa.Date(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('awarded_points', sa.Integer(), nullable=True),
    sa.Column('reviewer_profile_id', sa.Integer(), nullable=True),
    sa.Column('reviewer_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('review_comment', sa.Text(), server_default='', nullable=False),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['category_id'], ['proactive.achievement_categories.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['semester_id'], ['proactive.semesters.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    schema=SCHEMA
    )
    op.create_index('ix_achievements_profile_created', 'achievements', ['profile_id', 'created_at'], unique=False, schema=SCHEMA)
    op.create_index('ix_achievements_status_created', 'achievements', ['status', 'created_at'], unique=False, schema=SCHEMA)
    op.create_index(op.f('ix_proactive_achievements_semester_id'), 'achievements', ['semester_id'], unique=False, schema=SCHEMA)
    op.create_table('point_transactions',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('semester_id', sa.BigInteger(), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('full_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('study_group_id', sa.Integer(), nullable=True),
    sa.Column('study_group_title', sa.String(length=255), server_default='', nullable=False),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('source_ref', sa.String(length=64), nullable=False),
    sa.Column('points', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=300), server_default='', nullable=False),
    sa.Column('comment', sa.Text(), server_default='', nullable=False),
    sa.Column('actor_profile_id', sa.Integer(), nullable=True),
    sa.Column('actor_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['semester_id'], ['proactive.semesters.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('source', 'source_ref', 'profile_id', name='uq_point_transactions_source'),
    schema=SCHEMA
    )
    op.create_index('ix_point_transactions_semester_profile', 'point_transactions', ['semester_id', 'profile_id'], unique=False, schema=SCHEMA)
    op.create_table('prize_reservations',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('request_id', sa.BigInteger(), nullable=False),
    sa.Column('semester_id', sa.BigInteger(), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('prize_id', sa.BigInteger(), nullable=False),
    sa.Column('prize_title', sa.String(length=200), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('points', sa.Integer(), nullable=False),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['prize_id'], ['proactive.prizes.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['semester_id'], ['proactive.semesters.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('request_id'),
    schema=SCHEMA
    )
    op.create_index('ix_prize_reservations_semester_profile', 'prize_reservations', ['semester_id', 'profile_id'], unique=False, schema=SCHEMA)
    op.create_table('semester_results',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('semester_id', sa.BigInteger(), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=False),
    sa.Column('full_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('study_group_id', sa.Integer(), nullable=True),
    sa.Column('study_group_title', sa.String(length=255), server_default='', nullable=False),
    sa.Column('earned', sa.Integer(), nullable=False),
    sa.Column('spent', sa.Integer(), server_default='0', nullable=False),
    sa.Column('level_title', sa.String(length=120), server_default='', nullable=False),
    sa.ForeignKeyConstraint(['semester_id'], ['proactive.semesters.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('semester_id', 'profile_id', name='uq_semester_results_profile'),
    schema=SCHEMA
    )
    op.create_index(op.f('ix_proactive_semester_results_semester_id'), 'semester_results', ['semester_id'], unique=False, schema=SCHEMA)
    op.create_table('tracked_events',
    sa.Column('event_id', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('title', sa.String(length=500), server_default='', nullable=False),
    sa.Column('held_on', sa.Date(), nullable=True),
    sa.Column('semester_id', sa.BigInteger(), nullable=True),
    sa.Column('points', sa.Integer(), nullable=True),
    sa.Column('participants_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('participants', postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['semester_id'], ['proactive.semesters.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('event_id'),
    schema=SCHEMA
    )
    op.create_table('achievement_attachments',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('achievement_id', sa.BigInteger(), nullable=False),
    sa.Column('file_id', sa.BigInteger(), nullable=False),
    sa.Column('file_name', sa.String(length=255), nullable=False),
    sa.Column('content_type', sa.String(length=255), server_default='', nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['achievement_id'], ['proactive.achievements.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    schema=SCHEMA
    )
    op.create_index(op.f('ix_proactive_achievement_attachments_achievement_id'), 'achievement_attachments', ['achievement_id'], unique=False, schema=SCHEMA)


def downgrade() -> None:
    op.drop_index(op.f('ix_proactive_achievement_attachments_achievement_id'), table_name='achievement_attachments', schema=SCHEMA)
    op.drop_table('achievement_attachments', schema=SCHEMA)
    op.drop_table('tracked_events', schema=SCHEMA)
    op.drop_index(op.f('ix_proactive_semester_results_semester_id'), table_name='semester_results', schema=SCHEMA)
    op.drop_table('semester_results', schema=SCHEMA)
    op.drop_index('ix_prize_reservations_semester_profile', table_name='prize_reservations', schema=SCHEMA)
    op.drop_table('prize_reservations', schema=SCHEMA)
    op.drop_index('ix_point_transactions_semester_profile', table_name='point_transactions', schema=SCHEMA)
    op.drop_table('point_transactions', schema=SCHEMA)
    op.drop_index(op.f('ix_proactive_achievements_semester_id'), table_name='achievements', schema=SCHEMA)
    op.drop_index('ix_achievements_status_created', table_name='achievements', schema=SCHEMA)
    op.drop_index('ix_achievements_profile_created', table_name='achievements', schema=SCHEMA)
    op.drop_table('achievements', schema=SCHEMA)
    op.drop_table('settings', schema=SCHEMA)
    op.drop_index('uq_semesters_single_active', table_name='semesters', schema=SCHEMA, postgresql_where=sa.text("status = 'active'"))
    op.drop_table('semesters', schema=SCHEMA)
    op.drop_table('prizes', schema=SCHEMA)
    op.drop_table('activity_levels', schema=SCHEMA)
    op.drop_table('achievement_categories', schema=SCHEMA)
