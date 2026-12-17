"""Invalidate pending findings produced by the permissive name matcher.

Revision ID: 0002_strict_matching
Revises: 0001_science_initial
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_strict_matching"
down_revision = "0001_science_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text(
            "UPDATE science.found_publications SET confidence_score = 0, "
            "match_method = 'legacy_unverified' WHERE status = 'PENDING' "
            "AND match_method NOT IN ('orcid', 'scopus_id', 'strict_full_name', 'strict_initials')"
        )
    )


def downgrade():
    # Previous confidence values cannot be recovered reliably.
    pass
