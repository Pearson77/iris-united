"""Approved person identities; no rows or automatic activation.

Revision ID: 0003_approved_profile_aliases
Revises: 0002_event_import_tariffs
"""
from alembic import op
import sqlalchemy as sa

revision = '0003_approved_profile_aliases'
down_revision = '0002_event_import_tariffs'
branch_labels = None
depends_on = None

SQL = [r'''
CREATE FUNCTION proactive.validate_approved_profile_alias() RETURNS trigger
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,proactive AS $$
BEGIN
 IF NEW.enabled THEN
  PERFORM pg_advisory_xact_lock(7404,LEAST(NEW.profile_id,NEW.canonical_profile_id)::integer);
  PERFORM pg_advisory_xact_lock(7404,GREATEST(NEW.profile_id,NEW.canonical_profile_id)::integer);
  IF EXISTS(SELECT 1 FROM proactive.approved_profile_aliases WHERE enabled AND
    (profile_id=NEW.canonical_profile_id OR (canonical_profile_id=NEW.profile_id AND profile_id<>NEW.profile_id))) THEN
   RAISE EXCEPTION 'Approved person alias chains/cycles are not allowed' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NEW;
END $$
''', r'''
CREATE TRIGGER proactive_alias_validate BEFORE INSERT OR UPDATE ON proactive.approved_profile_aliases
FOR EACH ROW EXECUTE FUNCTION proactive.validate_approved_profile_alias()
''', r'''
CREATE FUNCTION proactive.canonicalize_approved_person() RETURNS trigger
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,proactive AS $$
DECLARE resolved bigint;
BEGIN
 -- Existing out-of-range soft references keep their pre-migration behavior.
 IF NEW.profile_id IS NULL OR NEW.profile_id<=0 OR NEW.profile_id>2147483647 THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(7404,NEW.profile_id::integer);
 SELECT canonical_profile_id INTO resolved FROM proactive.approved_profile_aliases
  WHERE profile_id=NEW.profile_id AND enabled;
 IF FOUND THEN NEW.profile_id:=resolved; END IF;
 RETURN NEW;
END $$
''', r'''
CREATE TRIGGER proactive_points_person BEFORE INSERT OR UPDATE OF profile_id ON proactive.point_transactions
FOR EACH ROW EXECUTE FUNCTION proactive.canonicalize_approved_person()
''', r'''
CREATE TRIGGER proactive_reservation_person BEFORE INSERT OR UPDATE OF profile_id ON proactive.prize_reservations
FOR EACH ROW EXECUTE FUNCTION proactive.canonicalize_approved_person()
''', r'''
CREATE TRIGGER proactive_achievement_person BEFORE INSERT OR UPDATE OF profile_id ON proactive.achievements
FOR EACH ROW EXECUTE FUNCTION proactive.canonicalize_approved_person()
''']


def upgrade():
 op.create_table('approved_profile_aliases',
  sa.Column('profile_id',sa.BigInteger(),primary_key=True),
  sa.Column('canonical_profile_id',sa.BigInteger(),nullable=False),
  sa.Column('enabled',sa.Boolean(),nullable=False,server_default=sa.text('false')),
  sa.Column('approval_ref',sa.String(100),nullable=False),
  sa.Column('created_at',sa.DateTime(timezone=True),nullable=False,server_default=sa.text('CURRENT_TIMESTAMP')),
  sa.CheckConstraint('profile_id>0 AND canonical_profile_id>0 AND profile_id<>canonical_profile_id',name='ck_proactive_alias_distinct'),
  sa.CheckConstraint('profile_id<=2147483647 AND canonical_profile_id<=2147483647',name='ck_proactive_alias_id_range'),schema='proactive')
 op.create_index('ix_proactive_alias_canonical','approved_profile_aliases',['canonical_profile_id'],schema='proactive')
 for sql in SQL:op.execute(sql)


def downgrade():
 op.execute('LOCK TABLE proactive.approved_profile_aliases IN ACCESS EXCLUSIVE MODE')
 op.execute("DO $$BEGIN IF EXISTS(SELECT 1 FROM proactive.approved_profile_aliases) THEN RAISE EXCEPTION 'Reconcile approved identities before downgrade'; END IF; END$$")
 for table,name in [('achievements','proactive_achievement_person'),('prize_reservations','proactive_reservation_person'),('point_transactions','proactive_points_person')]:
  op.execute(f'DROP TRIGGER {name} ON proactive.{table}')
 op.execute('DROP FUNCTION proactive.canonicalize_approved_person()')
 op.execute('DROP TRIGGER proactive_alias_validate ON proactive.approved_profile_aliases')
 op.execute('DROP FUNCTION proactive.validate_approved_profile_alias()')
 op.drop_table('approved_profile_aliases',schema='proactive')
