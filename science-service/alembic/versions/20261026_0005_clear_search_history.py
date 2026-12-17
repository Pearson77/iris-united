"""Clear search history and old queued jobs when deploying bounded discovery.

Revision ID: 0005_clear_search_history
Revises: 0004_restart_search

The deployment stops the API and worker before applying this migration.
Publications, findings and staff identifiers remain unchanged.
"""

import sqlalchemy as sa

from alembic import op

revision = "0005_clear_search_history"
down_revision = "0004_restart_search"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("DELETE FROM science.search_jobs"))


def downgrade():
    raise RuntimeError(
        "Search history cleanup is irreversible; restore a database backup."
    )
