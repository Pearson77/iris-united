"""Схема `science`: статьи, авторы-сотрудники, найденные статьи, научные ID, задания поиска.

Revision ID: 0001_science_initial
Revises:
Create Date: 2026-10-25
"""

from alembic import op
import sqlalchemy as sa

revision = "0001_science_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "science"


def _ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')

    op.create_table(
        "publications",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_en", sa.Text(), nullable=False, server_default=""),
        sa.Column("publication_type", sa.String(20), nullable=False, server_default="OTHER"),
        sa.Column("authors", sa.Text(), nullable=False, server_default=""),
        sa.Column("author_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("journal", sa.String(500), nullable=False, server_default=""),
        sa.Column("volume", sa.String(20), nullable=False, server_default=""),
        sa.Column("issue", sa.String(20), nullable=False, server_default=""),
        sa.Column("pages_from", sa.Integer(), nullable=True),
        sa.Column("pages_to", sa.Integer(), nullable=True),
        sa.Column("publisher", sa.String(500), nullable=False, server_default=""),
        sa.Column("doi", sa.String(200), nullable=False, server_default=""),
        sa.Column("openalex_id", sa.String(30), nullable=False, server_default=""),
        sa.Column("issn", sa.String(9), nullable=False, server_default=""),
        sa.Column("isbn", sa.String(20), nullable=False, server_default=""),
        sa.Column("full_citation", sa.Text(), nullable=False, server_default=""),
        sa.Column("annotation", sa.Text(), nullable=False, server_default=""),
        sa.Column("indexing", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("data_source", sa.String(20), nullable=False, server_default="MANUAL"),
        sa.Column("confidence_score", sa.Float(), nullable=False, server_default="1"),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("raw_data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_by_profile_id", sa.BigInteger(), nullable=True),
        _ts("last_synced_at", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        schema=SCHEMA,
    )
    op.create_index("ix_publications_year_created", "publications", ["year", "created_at"], schema=SCHEMA)
    op.create_index("ix_publications_doi", "publications", ["doi"], schema=SCHEMA)
    op.create_index("ix_publications_openalex", "publications", ["openalex_id"], schema=SCHEMA)
    # Дубли DOI / OpenAlex ID запрещены базой; пустые значения не конфликтуют.
    op.create_index(
        "uq_publications_doi",
        "publications",
        ["doi"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("doi <> ''"),
    )
    op.create_index(
        "uq_publications_openalex",
        "publications",
        ["openalex_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("openalex_id <> ''"),
    )

    op.create_table(
        "publication_authors",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "publication_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.publications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("profile_id", sa.BigInteger(), nullable=False),
        sa.Column("full_name", sa.String(512), nullable=False, server_default=""),
        _ts("created_at"),
        sa.UniqueConstraint("publication_id", "profile_id", name="uq_publication_author_profile"),
        schema=SCHEMA,
    )
    op.create_index("ix_publication_authors_profile", "publication_authors", ["profile_id"], schema=SCHEMA)

    op.create_table(
        "found_publications",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.BigInteger(), nullable=False),
        sa.Column("full_name", sa.String(512), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("authors", sa.Text(), nullable=False, server_default=""),
        sa.Column("doi", sa.String(200), nullable=False, server_default=""),
        sa.Column("openalex_id", sa.String(200), nullable=False, server_default=""),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("match_method", sa.String(40), nullable=False, server_default=""),
        sa.Column("raw_data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column(
            "publication_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.publications.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("decided_by_profile_id", sa.BigInteger(), nullable=True),
        _ts("decided_at", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        schema=SCHEMA,
    )
    op.create_index("ix_found_status_created", "found_publications", ["status", "created_at"], schema=SCHEMA)
    op.create_index("ix_found_profile_status", "found_publications", ["profile_id", "status"], schema=SCHEMA)
    op.create_index("ix_found_doi", "found_publications", ["doi"], schema=SCHEMA)
    op.create_index("ix_found_openalex", "found_publications", ["openalex_id"], schema=SCHEMA)

    op.create_table(
        "staff_identifiers",
        sa.Column("profile_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("orcid", sa.String(20), nullable=False, server_default=""),
        sa.Column("scopus_author_id", sa.String(20), nullable=False, server_default=""),
        sa.Column("elibrary_author_id", sa.String(20), nullable=False, server_default=""),
        sa.Column("wos_researcher_id", sa.String(30), nullable=False, server_default=""),
        sa.Column("spin_code", sa.String(20), nullable=False, server_default=""),
        sa.Column("rinc_id", sa.String(20), nullable=False, server_default=""),
        sa.Column("google_scholar_id", sa.String(30), nullable=False, server_default=""),
        sa.Column("zbmath_id", sa.String(50), nullable=False, server_default=""),
        sa.Column("arxiv_id", sa.String(50), nullable=False, server_default=""),
        sa.Column("researchgate_id", sa.String(100), nullable=False, server_default=""),
        _ts("updated_at"),
        schema=SCHEMA,
    )

    op.create_table(
        "search_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("requested_by_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        _ts("created_at"),
        _ts("started_at", nullable=True),
        _ts("finished_at", nullable=True),
        schema=SCHEMA,
    )
    op.create_index("ix_search_jobs_status_created", "search_jobs", ["status", "created_at"], schema=SCHEMA)
    op.create_index("ix_search_jobs_kind_created", "search_jobs", ["kind", "created_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("search_jobs", schema=SCHEMA)
    op.drop_table("staff_identifiers", schema=SCHEMA)
    op.drop_table("found_publications", schema=SCHEMA)
    op.drop_table("publication_authors", schema=SCHEMA)
    op.drop_table("publications", schema=SCHEMA)
