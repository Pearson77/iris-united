"""Default-empty approved identity mirror; sender application code unchanged."""
from alembic import op

revision = "20261023_sender_alias"
down_revision = "20261022_birthday_queue"
branch_labels = None
depends_on = None


DDL_STATEMENTS = ('CREATE TABLE sender.approved_profile_aliases (\n    profile_id integer PRIMARY KEY,\n    canonical_profile_id integer NOT NULL,\n    approved_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,\n    approval_ref text NOT NULL,\n    CONSTRAINT ck_sender_alias_positive CHECK (profile_id > 0 AND canonical_profile_id > 0),\n    CONSTRAINT ck_sender_alias_not_self CHECK (profile_id <> canonical_profile_id)\n)', 'CREATE INDEX ix_sender_alias_canonical ON sender.approved_profile_aliases(canonical_profile_id)', "CREATE FUNCTION sender.validate_approved_profile_alias() RETURNS trigger\nLANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, sender AS $$\nBEGIN\n    \n    PERFORM pg_advisory_xact_lock(7403, LEAST(NEW.profile_id, NEW.canonical_profile_id));\n    PERFORM pg_advisory_xact_lock(7403, GREATEST(NEW.profile_id, NEW.canonical_profile_id));\n    IF EXISTS (SELECT 1 FROM sender.approved_profile_aliases\n               WHERE profile_id = NEW.canonical_profile_id\n                  OR (canonical_profile_id = NEW.profile_id AND profile_id <> NEW.profile_id)) THEN\n        RAISE EXCEPTION 'Sender alias chains/cycles are not allowed' USING ERRCODE = '23514';\n    END IF;\n    RETURN NEW;\nEND $$", 'CREATE TRIGGER approved_profile_alias_validate\nBEFORE INSERT OR UPDATE ON sender.approved_profile_aliases\nFOR EACH ROW EXECUTE FUNCTION sender.validate_approved_profile_alias()', 'CREATE FUNCTION sender.canonicalize_button_response_profile() RETURNS trigger\nLANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, sender AS $$\nDECLARE resolved integer;\nBEGIN\n    IF NEW.recipient_profile_id IS NULL THEN RETURN NEW; END IF;\n    \n    \n    PERFORM pg_advisory_xact_lock(7403, NEW.recipient_profile_id);\n    SELECT canonical_profile_id INTO resolved\n      FROM sender.approved_profile_aliases WHERE profile_id = NEW.recipient_profile_id;\n    IF FOUND THEN NEW.recipient_profile_id := resolved; END IF;\n    RETURN NEW;\nEND $$', 'CREATE TRIGGER canonicalize_button_response_profile\nBEFORE INSERT OR UPDATE OF recipient_profile_id ON sender.broadcast_button_responses\nFOR EACH ROW EXECUTE FUNCTION sender.canonicalize_button_response_profile()', 'CREATE FUNCTION sender.canonicalize_callback_reply_profile() RETURNS trigger\nLANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, sender AS $$\nDECLARE resolved integer;\nBEGIN\n    IF NEW.profile_id IS NULL THEN RETURN NEW; END IF;\n    PERFORM pg_advisory_xact_lock(7403, NEW.profile_id);\n    SELECT canonical_profile_id INTO resolved\n      FROM sender.approved_profile_aliases WHERE profile_id = NEW.profile_id;\n    IF FOUND THEN NEW.profile_id := resolved; END IF;\n    RETURN NEW;\nEND $$', 'CREATE TRIGGER canonicalize_callback_reply_profile\nBEFORE INSERT OR UPDATE OF profile_id ON sender.callback_replies\nFOR EACH ROW EXECUTE FUNCTION sender.canonicalize_callback_reply_profile()')


def upgrade():
    for statement in DDL_STATEMENTS:
        op.execute(statement)


def downgrade():
    # Active approved mappings cannot silently disappear during rollback.
    bind = op.get_bind()
    if bind.exec_driver_sql("SELECT EXISTS(SELECT 1 FROM sender.approved_profile_aliases)").scalar():
        raise RuntimeError("Reconcile/revert active alias data before schema downgrade")
    op.execute("DROP TRIGGER canonicalize_button_response_profile ON sender.broadcast_button_responses")
    op.execute("DROP TRIGGER canonicalize_callback_reply_profile ON sender.callback_replies")
    op.execute("DROP FUNCTION sender.canonicalize_button_response_profile()")
    op.execute("DROP FUNCTION sender.canonicalize_callback_reply_profile()")
    op.execute("DROP TABLE sender.approved_profile_aliases")
    op.execute("DROP FUNCTION sender.validate_approved_profile_alias()")
