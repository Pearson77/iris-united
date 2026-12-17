"""Clear discovery and job history; retain only confirmed publications.

Revision ID: 0003_reset_discovery
Revises: 0002_strict_matching

Stop science-worker before applying this one-time destructive cleanup.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_reset_discovery"
down_revision = "0002_strict_matching"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "publications",
        sa.Column(
            "is_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        schema="science",
    )
    # needs_review and confidence describe matching quality, not user decisions.
    op.execute(
        sa.text(
            "UPDATE science.publications SET is_confirmed = true WHERE id IN "
            "(SELECT publication_id FROM science.found_publications "
            "WHERE status = 'CONFIRMED' AND publication_id IS NOT NULL)"
        )
    )
    op.execute(sa.text("DELETE FROM science.search_jobs"))
    op.execute(sa.text("DELETE FROM science.found_publications"))
    op.execute(
        sa.text(
            "DELETE FROM science.publication_authors WHERE publication_id IN "
            "(SELECT id FROM science.publications WHERE is_confirmed = false)"
        )
    )
    op.execute(sa.text("DELETE FROM science.publications WHERE is_confirmed = false"))


def downgrade():
    raise RuntimeError("Discovery cleanup is irreversible; restore a database backup.")
