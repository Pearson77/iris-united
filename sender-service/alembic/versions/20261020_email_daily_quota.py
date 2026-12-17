"""100 distinct recipients per Moscow day for the shared email account."""
from alembic import op
import sqlalchemy as sa

revision = "20261020_email_daily_quota"
down_revision = "20261020_broadcast_survey_points"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "email_quota_lock",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.CheckConstraint("id = 1", name="ck_email_quota_singleton"), schema="sender",
    )
    op.create_table(
        "email_quota_recipients",
        sa.Column("quota_date", sa.Date(), primary_key=True),
        sa.Column("address", sa.String(254), primary_key=True),
        sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=False), schema="sender",
    )
    op.execute("INSERT INTO sender.email_quota_lock (id) VALUES (1)")
    # Upgrade with the old worker stopped. Preserve already used addresses on
    # today's date. Legacy unknown/submitting rows lack an exact submit time:
    # count all of them once on the migration day, conservatively. They are NOT
    # replayed or seeded again on future days. Existing addresses were normalized
    # by the old outbox; lower/trim reconciles its historical casing.
    op.execute("""
        WITH day AS (
            SELECT (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::date AS d
        )
        INSERT INTO sender.email_quota_recipients (quota_date, address, reserved_at)
        SELECT day.d, lower(btrim(e.address)), clock_timestamp()
        FROM sender.email_deliveries e CROSS JOIN day
        WHERE e.address <> '' AND (
            (e.status = 'smtp_accepted'
             AND (e.accepted_at AT TIME ZONE 'Europe/Moscow')::date = day.d)
            OR e.status IN ('unknown', 'submitting')
        )
        GROUP BY day.d, lower(btrim(e.address))
        ON CONFLICT (quota_date, address) DO NOTHING
    """)


def downgrade():
    op.drop_table("email_quota_recipients", schema="sender")
    op.drop_table("email_quota_lock", schema="sender")
