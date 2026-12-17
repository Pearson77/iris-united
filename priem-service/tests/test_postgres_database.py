from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core import database
from core.session import db_backend_kind
from tools.migrate_sqlite_to_postgres import _insert_row, _sync_sequences, migrate


class PostgresDatabaseAdapterTest(unittest.TestCase):
    def tearDown(self) -> None:
        database._clear_schema_bootstrap_cache()

    def test_database_kind_detects_asyncpg_url(self) -> None:
        previous = os.environ.get("DATABASE_URL")
        try:
            for url in (
                "postgresql+asyncpg://user:pass@example.test/db",
                "postgresql+psycopg://user:pass@example.test/db",
            ):
                os.environ["DATABASE_URL"] = url
                self.assertEqual("postgresql", database.database_kind())
                self.assertEqual("postgresql", db_backend_kind())
        finally:
            if previous is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous

    def test_rewrites_sqlite_upserts_for_postgres(self) -> None:
        sql = "INSERT OR REPLACE INTO direction_sources(id, payload_json) VALUES (?, ?)"
        rewritten = database._translate_placeholders(
            database._rewrite_sql_for_postgres(sql)
        )
        self.assertIn("ON CONFLICT(id) DO UPDATE", rewritten)
        self.assertIn("VALUES ($1, $2)", rewritten)

    def test_migration_rejects_non_postgres_target(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".db") as sqlite_file:
            with self.assertRaises(ValueError):
                migrate(Path(sqlite_file.name), "sqlite:///target.db")

    def test_migration_rejects_untrusted_source_column_names(self) -> None:
        source = sqlite3.connect(":memory:")
        source.row_factory = sqlite3.Row
        row = source.execute(
            'SELECT 1 AS "id); DROP TABLE direction_sources; --"'
        ).fetchone()

        class Target:
            def execute(self, _sql: str, _values: tuple[object, ...]) -> None:
                raise AssertionError("unsafe migration SQL reached the target")

        with self.assertRaisesRegex(ValueError, "unsafe SQL identifier"):
            _insert_row(Target(), "direction_sources", row)

    def test_migration_syncs_postgres_sequences_after_explicit_ids(self) -> None:
        class FakeConnection:
            def __init__(self) -> None:
                self.sql: list[str] = []

            def execute(self, sql: str) -> None:
                self.sql.append(sql)

        conn = FakeConnection()
        _sync_sequences(conn, {"snapshots": 2, "exports": 1})
        self.assertEqual(2, len(conn.sql))
        self.assertIn("snapshots_id_seq", conn.sql[0])
        self.assertIn("exports_id_seq", conn.sql[1])

    def test_postgres_reset_script_does_not_reference_sqlite_sequence(self) -> None:
        class FakeConnection:
            def __init__(self) -> None:
                self.script = ""

            def executescript(self, script: str) -> None:
                self.script = script

            def commit(self) -> None:
                return None

            def rollback(self) -> None:
                return None

            def close(self) -> None:
                return None

        previous = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://user:pass@example.test/db"
        conn = FakeConnection()
        original_connect = database._impl._connect_postgres
        original_create_schema = database._impl._create_postgres_schema
        try:
            database._impl._connect_postgres = lambda: conn  # type: ignore[assignment]
            database._impl._create_postgres_schema = lambda connection: None  # type: ignore[assignment]
            database.reset_database()
            self.assertNotIn("sqlite_sequence", conn.script)
        finally:
            database._impl._connect_postgres = original_connect  # type: ignore[assignment]
            database._impl._create_postgres_schema = original_create_schema  # type: ignore[assignment]
            if previous is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous

    def test_postgres_session_does_not_run_schema_ddl(self) -> None:
        class FakeConnection:
            def __init__(self) -> None:
                self.closed = False

            def commit(self) -> None:
                return None

            def rollback(self) -> None:
                return None

            def close(self) -> None:
                self.closed = True

        previous = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://user:pass@example.test/db"
        schema_calls: list[FakeConnection] = []
        connections: list[FakeConnection] = []
        original_connect = database._impl._connect_postgres
        original_create_schema = database._impl._create_postgres_schema
        try:
            database._clear_schema_bootstrap_cache()
            database._impl._connect_postgres = lambda: (
                connections.append(FakeConnection()) or connections[-1]
            )  # type: ignore[assignment]
            database._impl._create_postgres_schema = lambda connection: (
                schema_calls.append(connection)
            )  # type: ignore[assignment]

            with database.session_scope():
                pass
            with database.session_scope():
                pass

            self.assertEqual(2, len(connections))
            self.assertEqual(0, len(schema_calls))
            self.assertTrue(all(connection.closed for connection in connections))
        finally:
            database._impl._connect_postgres = original_connect  # type: ignore[assignment]
            database._impl._create_postgres_schema = original_create_schema  # type: ignore[assignment]
            database._clear_schema_bootstrap_cache()
            if previous is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous

    def test_core_database_uses_infrastructure_session_scope(self) -> None:
        self.assertIs(database.session_scope, database._impl.session_scope)
        self.assertIs(database.reset_database, database._impl.reset_database)


if __name__ == "__main__":
    unittest.main()
