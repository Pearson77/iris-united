"""One accepted vote per platform profile and broadcast, across channels."""
from alembic import op
import sqlalchemy as sa
revision="20261022_unique_survey_votes"
down_revision="20261022_callback_replies"
branch_labels=None
depends_on=None

def upgrade():
    # Preserve removed duplicate records as JSON before enforcing uniqueness.
    op.execute("CREATE TABLE sender.broadcast_response_duplicates (original_id INTEGER PRIMARY KEY, canonical_id INTEGER NOT NULL, snapshot JSONB NOT NULL, archived_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    op.execute("""WITH ranked AS (
        SELECT id, min(id) OVER (PARTITION BY broadcast_id, CASE WHEN recipient_profile_id IS NOT NULL THEN 'p:'||recipient_profile_id WHEN employee_id IS NOT NULL THEN 'e:'||employee_id ELSE 'r:'||id END) canonical_id
        FROM sender.broadcast_button_responses)
        INSERT INTO sender.broadcast_response_duplicates(original_id,canonical_id,snapshot)
        SELECT r.id,k.canonical_id,to_jsonb(r) FROM sender.broadcast_button_responses r JOIN ranked k USING(id) WHERE r.id<>k.canonical_id""")
    op.execute("DELETE FROM sender.broadcast_button_responses WHERE id IN (SELECT original_id FROM sender.broadcast_response_duplicates)")
    op.create_index("uq_button_response_profile","broadcast_button_responses",["broadcast_id","recipient_profile_id"],unique=True,schema="sender",postgresql_where=sa.text("recipient_profile_id IS NOT NULL"))
    op.create_index("uq_button_response_legacy_employee","broadcast_button_responses",["broadcast_id","employee_id"],unique=True,schema="sender",postgresql_where=sa.text("recipient_profile_id IS NULL AND employee_id IS NOT NULL"))

def downgrade():
    op.drop_index("uq_button_response_profile",table_name="broadcast_button_responses",schema="sender")
    op.drop_index("uq_button_response_legacy_employee",table_name="broadcast_button_responses",schema="sender")
    op.execute("INSERT INTO sender.broadcast_button_responses SELECT (jsonb_populate_record(NULL::sender.broadcast_button_responses,snapshot)).* FROM sender.broadcast_response_duplicates ON CONFLICT(id) DO NOTHING")
    op.drop_table("broadcast_response_duplicates",schema="sender")
