
from __future__ import annotations

import argparse
import asyncio
import os

import asyncpg

TARGET_REVISION = "0001_users_initial"


ROLES = [
    ("student", "Студент", 10),
    ("employee", "Сотрудник", 20),
    ("curator", "Куратор", 30),
    ("deputy_department_head", "Зам. заведующего кафедрой", 39),
    ("department_head", "Заведующий кафедрой", 40),
    ("academic_office", "Сотрудник УО", 50),
    ("deputy_director", "Заместитель директора", 59),
    ("director", "Директор института", 60),
    ("admin", "Администратор", 70),
]

PERMISSIONS = [
    "bot.interact",
    "stats.admission.view",
    "stats.curated.view",
    "stats.view_all",
    "broadcast.group.send",
    "broadcast.department.send",
    "broadcast.institute.send",
    "curators.manage",
    "users.manage",
    "structure.manage",
    "logs.view",
    "logs.view_all",
    "system.admin",
]

_DEPARTMENT_HEAD_PERMS = [
    "bot.interact",
    "stats.admission.view",
    "stats.curated.view",
    "curators.manage",
    "broadcast.department.send",
]
_DIRECTOR_PERMS = [
    "bot.interact",
    "stats.admission.view",
    "stats.view_all",
    "broadcast.institute.send",
    "curators.manage",
    "users.manage",
    "structure.manage",
    "logs.view_all",
]

ROLE_PERMISSIONS = {
    "student": ["bot.interact"],
    "employee": ["bot.interact", "stats.admission.view"],
    "curator": [
        "bot.interact",
        "stats.admission.view",
        "stats.curated.view",
        "broadcast.group.send",
    ],
    "deputy_department_head": list(_DEPARTMENT_HEAD_PERMS),
    "department_head": list(_DEPARTMENT_HEAD_PERMS),
    "academic_office": [
        "bot.interact",
        "stats.admission.view",
        "stats.view_all",
        "broadcast.institute.send",
        "logs.view",
    ],
    "deputy_director": list(_DIRECTOR_PERMS),
    "director": list(_DIRECTOR_PERMS),
    "admin": ["system.admin"],
}


ROLE_MAP = {
    "superuser": ["admin"],
    "stats": ["academic_office"],
    "sender": ["academic_office"],
}


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    return "postgresql://" + rest if "+" in scheme else url


async def _schema_exists(conn: asyncpg.Connection, name: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = $1", name
        )
    )


async def _table_exists(conn: asyncpg.Connection, schema: str, table: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = $1 AND table_name = $2",
            schema,
            table,
        )
    )


async def _run(conn: asyncpg.Connection, log) -> None:

    auth_exists = await _schema_exists(conn, "auth")
    users_exists = await _schema_exists(conn, "users")
    if auth_exists and not users_exists:
        log("rename schema auth -> users")
        await conn.execute("ALTER SCHEMA auth RENAME TO users")
        legacy_schema = "users"
    elif auth_exists:
        log("both auth and users schemas exist; migrate legacy data from auth")
        legacy_schema = "auth"
    else:
        legacy_schema = "users"
    await conn.execute("CREATE SCHEMA IF NOT EXISTS users")
    if legacy_schema == "users" and await _table_exists(
        conn, "users", "alembic_version_auth"
    ):
        log("rename alembic_version_auth -> alembic_version_users")
        await conn.execute(
            "ALTER TABLE users.alembic_version_auth RENAME TO alembic_version_users"
        )

    log("extend users.roles and seed roles/permissions/matrix")
    await conn.execute(
        "ALTER TABLE users.roles ADD COLUMN IF NOT EXISTS name VARCHAR(128) NOT NULL DEFAULT ''"
    )
    await conn.execute(
        "ALTER TABLE users.roles ADD COLUMN IF NOT EXISTS level INTEGER NOT NULL DEFAULT 0"
    )
    await conn.execute(
        "ALTER TABLE users.roles ADD COLUMN IF NOT EXISTS is_system BOOLEAN NOT NULL DEFAULT false"
    )
    for code, name, level in ROLES:
        await conn.execute(
            """
            INSERT INTO users.roles (code, name, description, level, is_system)
            VALUES ($1, $2, $2, $3, true)
            ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, level = EXCLUDED.level, is_system = true
            """,
            code,
            name,
            level,
        )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users.permissions (
            id SERIAL PRIMARY KEY,
            code VARCHAR(64) NOT NULL UNIQUE,
            description VARCHAR(255) NOT NULL DEFAULT ''
        )
        """
    )
    for code in PERMISSIONS:
        await conn.execute(
            "INSERT INTO users.permissions (code) VALUES ($1) ON CONFLICT (code) DO NOTHING",
            code,
        )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users.role_permissions (
            id SERIAL PRIMARY KEY,
            role_id INTEGER NOT NULL REFERENCES users.roles(id) ON DELETE CASCADE,
            permission_id INTEGER NOT NULL REFERENCES users.permissions(id) ON DELETE CASCADE,
            CONSTRAINT uq_role_permissions_role_permission UNIQUE (role_id, permission_id)
        )
        """
    )
    for code, perms in ROLE_PERMISSIONS.items():
        for perm in perms:
            await conn.execute(
                """
                INSERT INTO users.role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM users.roles r, users.permissions p
                WHERE r.code = $1 AND p.code = $2
                ON CONFLICT ON CONSTRAINT uq_role_permissions_role_permission DO NOTHING
                """,
                code,
                perm,
            )

    log("create profiles/accounts/profile_roles and rebuild session tables")
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users.profiles (
            id SERIAL PRIMARY KEY,
            surname VARCHAR(255) NOT NULL DEFAULT '',
            first_name VARCHAR(255) NOT NULL DEFAULT '',
            patronymic VARCHAR(255) NOT NULL DEFAULT '',
            full_name VARCHAR(512) NOT NULL DEFAULT '',
            max_user_id BIGINT UNIQUE,
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users.accounts (
            id SERIAL PRIMARY KEY,
            profile_id INTEGER NOT NULL UNIQUE REFERENCES users.profiles(id) ON DELETE CASCADE,
            username VARCHAR(255) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users.profile_roles (
            id SERIAL PRIMARY KEY,
            profile_id INTEGER NOT NULL REFERENCES users.profiles(id) ON DELETE CASCADE,
            role_id INTEGER NOT NULL REFERENCES users.roles(id) ON DELETE CASCADE,
            CONSTRAINT uq_profile_roles_profile_role UNIQUE (profile_id, role_id)
        )
        """
    )
    for table in ("access_sessions", "refresh_sessions"):
        await conn.execute(f"DROP TABLE IF EXISTS users.{table}")
        await conn.execute(
            f"""
            CREATE TABLE users.{table} (
                token VARCHAR(128) PRIMARY KEY,
                account_id INTEGER NOT NULL REFERENCES users.accounts(id) ON DELETE CASCADE,
                username VARCHAR(255) NOT NULL,
                expires_at TIMESTAMPTZ NOT NULL
            )
            """
        )

    if await _table_exists(conn, legacy_schema, "admin_users"):
        admins = await conn.fetch(
            f"SELECT id, username, password_hash, is_active, created_at, updated_at "
            f"FROM {legacy_schema}.admin_users"
        )
        log(f"migrate {len(admins)} admin_users -> profiles+accounts")
        for admin in admins:
            if await conn.fetchval(
                "SELECT 1 FROM users.accounts WHERE username = $1", admin["username"]
            ):
                continue
            profile_id = await conn.fetchval(
                """
                INSERT INTO users.profiles (full_name, is_active, created_at, updated_at)
                VALUES ($1, $2, COALESCE($3::timestamptz, now()), COALESCE($4::timestamptz, now()))
                RETURNING id
                """,
                admin["username"],
                admin["is_active"],
                admin["created_at"],
                admin["updated_at"],
            )
            await conn.execute(
                """
                INSERT INTO users.accounts
                    (profile_id, username, password_hash, is_active, created_at, updated_at)
                VALUES (
                    $1, $2, $3, $4,
                    COALESCE($5::timestamptz, now()), COALESCE($6::timestamptz, now())
                )
                """,
                profile_id,
                admin["username"],
                admin["password_hash"],
                admin["is_active"],
                admin["created_at"],
                admin["updated_at"],
            )
            old_codes = await conn.fetch(
                f"""
                SELECT r.code FROM {legacy_schema}.admin_user_roles ur
                JOIN {legacy_schema}.roles r ON r.id = ur.role_id
                WHERE ur.admin_user_id = $1
                """,
                admin["id"],
            )
            new_codes = {c for row in old_codes for c in ROLE_MAP.get(row["code"], [])}
            for code in new_codes:
                await conn.execute(
                    """
                    INSERT INTO users.profile_roles (profile_id, role_id)
                    SELECT $1, id FROM users.roles WHERE code = $2
                    ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role DO NOTHING
                    """,
                    profile_id,
                    code,
                )

    if await _table_exists(conn, "sender", "employees"):
        employees = await conn.fetch(
            """
            SELECT max_user_id, full_name, surname, first_name, patronymic,
                   created_at, updated_at
            FROM sender.employees
            WHERE max_user_id IS NOT NULL
            """
        )
        log(f"copy {len(employees)} sender.employees -> profiles (by max_user_id)")
        for emp in employees:
            await conn.execute(
                """
                INSERT INTO users.profiles
                    (max_user_id, full_name, surname, first_name, patronymic, created_at, updated_at)
                VALUES (
                    $1, $2, $3, $4, $5,
                    COALESCE($6::timestamptz, now()), COALESCE($7::timestamptz, now())
                )
                ON CONFLICT (max_user_id) DO NOTHING
                """,
                emp["max_user_id"],
                emp["full_name"],
                emp["surname"],
                emp["first_name"],
                emp["patronymic"],
                emp["created_at"],
                emp["updated_at"],
            )

    log(f"drop legacy tables from {legacy_schema}")
    if legacy_schema == "auth":
        await conn.execute("DROP TABLE IF EXISTS auth.access_sessions")
        await conn.execute("DROP TABLE IF EXISTS auth.refresh_sessions")
    await conn.execute(f"DROP TABLE IF EXISTS {legacy_schema}.admin_user_roles")
    await conn.execute(f"DROP TABLE IF EXISTS {legacy_schema}.admin_users")
    await conn.execute(f"DROP TABLE IF EXISTS {legacy_schema}.action_logs")

    log(f"stamp alembic_version_users -> {TARGET_REVISION}")
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users.alembic_version_users (
            version_num VARCHAR(32) NOT NULL CONSTRAINT alembic_version_users_pkc PRIMARY KEY
        )
        """
    )
    await conn.execute("DELETE FROM users.alembic_version_users")
    await conn.execute(
        "INSERT INTO users.alembic_version_users (version_num) VALUES ($1)",
        TARGET_REVISION,
    )


async def _main(args: argparse.Namespace) -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(args.database_url))
    prefix = "APPLY" if args.apply else "DRY-RUN"

    def log(msg: str) -> None:
        print(f"  [{prefix}] {msg}")

    try:
        tx = conn.transaction()
        await tx.start()
        try:
            await _run(conn, log)
            if args.apply:
                await tx.commit()
                print("Done. Migration committed.")
            else:
                await tx.rollback()
                print("Dry-run complete (rolled back). Re-run with --apply to commit.")
        except Exception:
            await tx.rollback()
            raise
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate auth schema -> users schema (one-shot)"
    )
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit changes (default: dry-run rollback)",
    )
    args = parser.parse_args()
    if not args.database_url:
        parser.error("no database URL: pass --database-url or set DATABASE_URL")
    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
