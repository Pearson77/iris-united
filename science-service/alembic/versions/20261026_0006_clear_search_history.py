"""Clear search runs when deploying stricter author discovery.

The deployment stops the API and worker before migration.
Publications, findings and saved identifiers are preserved.
"""

import sqlalchemy as sa

from alembic import op

revision = "0006_clear_search_history"
down_revision = "0005_clear_search_history"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("DELETE FROM science.search_jobs"))


def downgrade():
    raise RuntimeError(
        "Search history cleanup is irreversible; restore a database backup."
    )
