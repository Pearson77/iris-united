"""Execute the destructive migration on an isolated database with real Alembic ops."""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_reset_removes_all_findings_jobs_and_only_unconfirmed_publications():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic/versions/20261025_0003_reset_discovery.py"
    )
    spec = importlib.util.spec_from_file_location("reset_discovery", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS science")
        connection.exec_driver_sql(
            "CREATE TABLE science.publications (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, confidence_score REAL, needs_review BOOLEAN)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE science.publication_authors (id INTEGER PRIMARY KEY, publication_id INTEGER REFERENCES publications(id) ON DELETE CASCADE, profile_id INTEGER)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE science.found_publications (id INTEGER PRIMARY KEY, status TEXT, publication_id INTEGER REFERENCES publications(id) ON DELETE SET NULL, decided_by_profile_id INTEGER)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE science.search_jobs (id INTEGER PRIMARY KEY, status TEXT)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE science.staff_identifiers (profile_id INTEGER PRIMARY KEY, orcid TEXT)"
        )
        # An older, low-confidence but explicitly confirmed paper must survive.
        connection.exec_driver_sql(
            "INSERT INTO science.publications VALUES (1, 'Confirmed old', 2024, 0.8, true), (2, 'Confirmed shared', 2026, 0.95, false), (3, 'High confidence only', 2026, 1.0, false), (4, 'Manual without confirmation', 2026, 1.0, false), (5, 'Rejected', 2026, 0.95, false)"
        )
        connection.exec_driver_sql(
            "INSERT INTO science.publication_authors VALUES (1,1,10),(2,2,10),(3,2,11),(4,3,10),(5,4,10),(6,5,11)"
        )
        connection.exec_driver_sql(
            "INSERT INTO science.found_publications VALUES (1,'CONFIRMED',1,10),(2,'CONFIRMED',2,11),(3,'PENDING',2,NULL),(4,'PENDING',3,NULL),(5,'REJECTED',5,11),(6,'CONFIRMED',NULL,10)"
        )
        connection.exec_driver_sql(
            "INSERT INTO science.search_jobs VALUES (1,'queued'),(2,'running'),(3,'done'),(4,'failed')"
        )
        connection.exec_driver_sql(
            "INSERT INTO science.staff_identifiers VALUES (10,'0000-0002-1825-0097')"
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        assert connection.exec_driver_sql(
            "SELECT id,title,year,is_confirmed FROM science.publications ORDER BY id"
        ).all() == [(1, "Confirmed old", 2024, 1), (2, "Confirmed shared", 2026, 1)]
        assert connection.exec_driver_sql(
            "SELECT id,publication_id,profile_id FROM science.publication_authors ORDER BY id"
        ).all() == [(1, 1, 10), (2, 2, 10), (3, 2, 11)]
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM science.found_publications"
            ).scalar_one()
            == 0
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM science.search_jobs"
            ).scalar_one()
            == 0
        )
        assert (
            connection.exec_driver_sql(
                "SELECT orcid FROM science.staff_identifiers"
            ).scalar_one()
            == "0000-0002-1825-0097"
        )
        with pytest.raises(RuntimeError, match="irreversible"):
            migration.downgrade()
    engine.dispose()
