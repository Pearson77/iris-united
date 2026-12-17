"""Restore the revision recorded by deployed sender databases.

This revision was applied to production, but its migration file was not kept in
the repository.  The checked-in model and the preceding migration already
describe the required schema, so the missing node intentionally contains no
DDL.  Keeping the original revision identifier lets Alembic traverse the real
deployment history without an unsafe manual ``stamp``.

Revision ID: 20260826_duplicate_rows
Revises: 20260824_recipient_vars
Create Date: 2026-08-26

"""

from __future__ import annotations

revision = "20260826_duplicate_rows"
down_revision = "20260824_recipient_vars"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Preserve the schema already described by the parent revision."""


def downgrade() -> None:
    """Move only the Alembic version marker back to the parent revision."""
