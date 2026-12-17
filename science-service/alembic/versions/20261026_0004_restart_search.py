"""Clear search job history and enqueue a fresh run of all four sources.

Revision ID: 0004_restart_search
Revises: 0003_reset_discovery

The deployment stops the API and worker before migrations. Existing publications,
findings and staff identifiers are intentionally preserved.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision = "0004_restart_search"
down_revision = "0003_reset_discovery"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("DELETE FROM science.search_jobs"))
    jobs = sa.table(
        "search_jobs",
        sa.column("kind", sa.String(20)),
        sa.column("params", sa.JSON()),
        sa.column("status", sa.String(20)),
        sa.column("result", sa.JSON()),
        sa.column("error", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        schema="science",
    )
    now = datetime.now(timezone.utc)
    day = now.astimezone(ZoneInfo("Europe/Moscow")).date().isoformat()
    op.bulk_insert(
        jobs,
        [
            {
                "kind": kind,
                "params": {"scheduled_date": day, "trigger": "history_reset"},
                "status": "queued",
                "result": {},
                "error": "",
                "created_at": now,
            }
            for kind in ("cyberleninka", "orcid_all", "crossref_search", "openalex")
        ],
    )


def downgrade():
    raise RuntimeError(
        "Search history cleanup is irreversible; restore a database backup."
    )
