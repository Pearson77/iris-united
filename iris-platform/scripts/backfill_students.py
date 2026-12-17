
from __future__ import annotations

import argparse
import asyncio
import os

import asyncpg

EMPLOYEE_ROLE = "employee"
STUDENT_ROLE = "student"


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    return "postgresql://" + rest if "+" in scheme else url


async def _table_exists(conn: asyncpg.Connection, schema: str, table: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = $1 AND table_name = $2",
            schema,
            table,
        )
    )


async def _run(conn: asyncpg.Connection, log) -> None:
    if not await _table_exists(conn, "sender", "employees"):
        log("sender.employees not found -- nothing to backfill")
        return
    if not await _table_exists(conn, "users", "profiles"):
        log("users.profiles not found -- start users-service once first")
        return

    employee_role_id = await conn.fetchval(
        "SELECT id FROM users.roles WHERE code = $1", EMPLOYEE_ROLE
    )
    if employee_role_id is None:
        log("employee role missing -- start users-service once so roles are seeded")
        return
    student_role_id = await conn.fetchval(
        "SELECT id FROM users.roles WHERE code = $1", STUDENT_ROLE
    )

    employees = await conn.fetch(
        """
        SELECT max_user_id, full_name, surname, first_name, patronymic, created_at, updated_at
        FROM sender.employees
        WHERE max_user_id IS NOT NULL
        """
    )
    log(f"found {len(employees)} bot users in sender.employees")

    created = 0
    role_added = 0
    student_role_removed = 0
    for emp in employees:
        profile_id = await conn.fetchval(
            "SELECT id FROM users.profiles WHERE max_user_id = $1", emp["max_user_id"]
        )
        if profile_id is None:
            profile_id = await conn.fetchval(
                """
                INSERT INTO users.profiles
                    (max_user_id, full_name, surname, first_name, patronymic, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, COALESCE($6::timestamptz, now()), COALESCE($7::timestamptz, now()))
                RETURNING id
                """,
                emp["max_user_id"],
                emp["full_name"],
                emp["surname"],
                emp["first_name"],
                emp["patronymic"],
                emp["created_at"],
                emp["updated_at"],
            )
            created += 1
        added = await conn.fetchval(
            """
            INSERT INTO users.profile_roles (profile_id, role_id)
            VALUES ($1, $2)
            ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role DO NOTHING
            RETURNING id
            """,
            profile_id,
            employee_role_id,
        )
        if added is not None:
            role_added += 1
        if student_role_id is not None:
            removed = await conn.fetchval(
                """
                DELETE FROM users.profile_roles
                WHERE profile_id = $1 AND role_id = $2
                RETURNING id
                """,
                profile_id,
                student_role_id,
            )
            if removed is not None:
                student_role_removed += 1

    log(
        f"profiles created: {created}; employee role granted: {role_added}; "
        f"student role removed: {student_role_removed}"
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
                print("Done. Backfill committed.")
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
        description="Backfill sender.employees -> users.profiles (employees)"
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
