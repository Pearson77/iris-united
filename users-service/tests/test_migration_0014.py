from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20260809_0014_bot_hooks_permission.py"
)
SPEC = importlib.util.spec_from_file_location("migration_0014", MIGRATION_PATH)
assert SPEC is not None and SPEC.loader is not None
migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migration)


def _connection():
    engine = sa.create_engine("sqlite://")
    connection = engine.connect()
    transaction = connection.begin()
    connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS users")
    connection.exec_driver_sql(
        "CREATE TABLE users.permissions ("
        "id INTEGER PRIMARY KEY, code VARCHAR(64) UNIQUE NOT NULL, "
        "description VARCHAR(255) NOT NULL)"
    )
    connection.exec_driver_sql(
        "CREATE TABLE users.role_permissions ("
        "id INTEGER PRIMARY KEY, role_id INTEGER NOT NULL, "
        "permission_id INTEGER NOT NULL, UNIQUE(role_id, permission_id))"
    )
    return engine, connection, transaction


def test_permission_rename_preserves_id_and_role_links() -> None:
    engine, connection, transaction = _connection()
    try:
        connection.execute(
            sa.text(
                "INSERT INTO users.permissions (id, code, description) "
                "VALUES (10, :code, 'old')"
            ),
            {"code": migration.OLD_CODE},
        )
        connection.exec_driver_sql(
            "INSERT INTO users.role_permissions (role_id, permission_id) VALUES (7, 10)"
        )

        migration._rename_or_merge_permission(
            connection,
            old_code=migration.OLD_CODE,
            new_code=migration.NEW_CODE,
            description="Просмотр хуков ботов",
        )

        assert connection.execute(
            sa.text("SELECT id, code, description FROM users.permissions")
        ).all() == [(10, migration.NEW_CODE, "Просмотр хуков ботов")]
        assert connection.execute(
            sa.text("SELECT role_id, permission_id FROM users.role_permissions")
        ).all() == [(7, 10)]
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_permission_merge_handles_both_codes_without_duplicate_links() -> None:
    engine, connection, transaction = _connection()
    try:
        connection.execute(
            sa.text(
                "INSERT INTO users.permissions (id, code, description) VALUES "
                "(10, :old_code, 'old'), (20, :new_code, 'new')"
            ),
            {"old_code": migration.OLD_CODE, "new_code": migration.NEW_CODE},
        )
        connection.exec_driver_sql(
            "INSERT INTO users.role_permissions (role_id, permission_id) VALUES "
            "(7, 10), (7, 20), (8, 10)"
        )

        migration._rename_or_merge_permission(
            connection,
            old_code=migration.OLD_CODE,
            new_code=migration.NEW_CODE,
            description="Просмотр хуков ботов",
        )

        assert connection.execute(
            sa.text("SELECT id, code, description FROM users.permissions")
        ).all() == [(20, migration.NEW_CODE, "Просмотр хуков ботов")]
        assert connection.execute(
            sa.text(
                "SELECT role_id, permission_id FROM users.role_permissions "
                "ORDER BY role_id"
            )
        ).all() == [(7, 20), (8, 20)]
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()
