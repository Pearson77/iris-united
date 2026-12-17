from __future__ import annotations

from core.database import database_kind, session_scope


TABLES = [
    "direction_sources",
    "snapshots",
    "historical_baselines",
    "action_logs",
    "exports",
    "bot_settings",
    "sessions",
]


def main() -> None:
    print(f"kind: {database_kind()}")
    with session_scope() as conn:
        for table in TABLES:
            row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            print(f"{table}: {row['n']}")


if __name__ == "__main__":
    main()
