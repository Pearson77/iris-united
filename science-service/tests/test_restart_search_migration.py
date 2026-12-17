import importlib.util
from datetime import date
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from src.db.models import SearchJob


def test_restart_clears_all_job_statuses_and_preserves_scientific_data():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic/versions/20261026_0004_restart_search.py"
    )
    spec = importlib.util.spec_from_file_location("restart_search", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS science")
        SearchJob.__table__.create(connection)
        for name in (
            "publications",
            "publication_authors",
            "found_publications",
            "staff_identifiers",
        ):
            connection.exec_driver_sql(
                f"CREATE TABLE science.{name} (id INTEGER, value TEXT)"
            )
            connection.exec_driver_sql(
                f"INSERT INTO science.{name} VALUES (1, 'preserved')"
            )
        connection.execute(
            sa.insert(SearchJob.__table__),
            [
                {"kind": "old", "status": status, "params": {"old": True}}
                for status in ("queued", "running", "done", "failed")
            ],
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        rows = (
            connection.execute(sa.select(SearchJob.__table__).order_by(SearchJob.id))
            .mappings()
            .all()
        )
        assert [row["kind"] for row in rows] == [
            "cyberleninka",
            "orcid_all",
            "crossref_search",
            "openalex",
        ]
        assert all(
            row["status"] == "queued" and not row["result"] and not row["error"]
            for row in rows
        )
        for row in rows:
            assert row["params"]["trigger"] == "history_reset"
            assert date.fromisoformat(row["params"]["scheduled_date"])
            assert "subdivision_ids" not in row["params"]
        for name in (
            "publications",
            "publication_authors",
            "found_publications",
            "staff_identifiers",
        ):
            assert connection.exec_driver_sql(
                f"SELECT * FROM science.{name}"
            ).all() == [(1, "preserved")]
    engine.dispose()
