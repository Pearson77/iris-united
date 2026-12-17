from __future__ import annotations

import argparse
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from core import database


TABLES = [
    "direction_sources",
    "snapshots",
    "historical_baselines",
    "action_logs",
    "exports",
    "bot_settings",
    "sessions",
]

SEQUENCE_TABLES = {
    "snapshots": "snapshots_id_seq",
    "historical_baselines": "historical_baselines_id_seq",
    "action_logs": "action_logs_id_seq",
    "exports": "exports_id_seq",
}

_SQL_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _quote_identifier(value: str) -> str:
    """Проверить и заключить локальный SQL-идентификатор в кавычки."""
    if not _SQL_IDENTIFIER.fullmatch(value):
        raise ValueError(f"unsafe SQL identifier: {value!r}")
    return f'"{value}"'


def _sqlite_connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _columns(row: sqlite3.Row) -> list[str]:
    return list(row.keys())


def _insert_row(conn: Any, table: str, row: sqlite3.Row) -> None:
    columns = _columns(row)
    placeholders = ", ".join("?" for _ in columns)
    table_sql = _quote_identifier(table)
    column_sql = ", ".join(_quote_identifier(column) for column in columns)
    values = tuple(row[column] for column in columns)

    conflict = ""
    if table == "direction_sources" or table == "bot_settings":
        conflict = " ON CONFLICT(id) DO UPDATE SET payload_json = EXCLUDED.payload_json"
    elif table == "sessions":
        conflict = " ON CONFLICT(token) DO UPDATE SET username = EXCLUDED.username"

    conn.execute(
        f"INSERT INTO {table_sql}({column_sql}) VALUES ({placeholders}){conflict}",
        values,
    )


def _sync_sequences(conn: Any, counts: dict[str, int]) -> None:
    for table, sequence in SEQUENCE_TABLES.items():
        if counts.get(table, 0) <= 0:
            continue
        table_sql = _quote_identifier(table)
        sequence_sql = _quote_identifier(sequence)
        conn.execute(
            f"SELECT setval('{sequence_sql}', "
            f"COALESCE((SELECT MAX(id) FROM {table_sql}), 1), true)"
        )


def migrate(sqlite_path: Path, database_url: str) -> dict[str, int]:
    """Переносит данные в целевую базу."""
    if not sqlite_path.exists():
        raise FileNotFoundError(sqlite_path)
    if not database_url.startswith(
        ("postgresql://", "postgresql+asyncpg://", "postgres://")
    ):
        raise ValueError("target DATABASE_URL must be a PostgreSQL URL")

    previous_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    counts: dict[str, int] = {}
    try:
        with _sqlite_connect(sqlite_path) as source, database.session_scope() as target:
            for table in TABLES:
                table_sql = _quote_identifier(table)
                target.execute(f"DELETE FROM {table_sql}")
                rows = source.execute(f"SELECT * FROM {table_sql}").fetchall()
                for row in rows:
                    _insert_row(target, table, row)
                counts[table] = len(rows)
            _sync_sequences(target, counts)
    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate local priem-iptip SQLite JSON tables to PostgreSQL."
    )
    parser.add_argument(
        "--sqlite", default="priem-iptip.db", help="Path to source SQLite database."
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="Target PostgreSQL URL. Defaults to DATABASE_URL.",
    )
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("DATABASE_URL or --database-url is required")

    counts = migrate(Path(args.sqlite), args.database_url)
    for table, count in counts.items():
        print(f"{table}: {count}")


if __name__ == "__main__":
    main()
