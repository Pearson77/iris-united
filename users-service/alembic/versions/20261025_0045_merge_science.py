"""Join science permissions and the current users-service migration history.

Both published revision identities are preserved so installations on either
branch can advance to a single head without reapplying existing migrations.
"""
revision = "0045_merge_science"
down_revision = ("0044_proactive_review_unit", "0038_science_permissions")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
