
from __future__ import annotations

import argparse
import asyncio
import os

import asyncpg

SCHEMA = "users"
KNOWN_ROLES = (
    "student",
    "student_curator",
    "employee",
    "laboratory_assistant",
    "engineer",
    "teacher",
    "curator",
    "deputy_laboratory_head",
    "laboratory_head",
    "deputy_department_head",
    "department_head",
    "academic_office",
    "academic_office_head",
    "deputy_director",
    "director",
    "admin",
)


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    if "+" in scheme:
        return "postgresql://" + rest
    return url


async def _list_users(conn: asyncpg.Connection) -> list[asyncpg.Record]:
    return await conn.fetch(
        f"""
        SELECT a.id,
               a.username,
               a.is_active,
               COALESCE(
                   array_agg(r.code ORDER BY r.code) FILTER (WHERE r.code IS NOT NULL),
                   '{{}}'
               ) AS roles
        FROM {SCHEMA}.accounts a
        JOIN {SCHEMA}.profiles p ON p.id = a.profile_id
        LEFT JOIN {SCHEMA}.profile_roles pr ON pr.profile_id = p.id
        LEFT JOIN {SCHEMA}.roles r ON r.id = pr.role_id
        GROUP BY a.id, a.username, a.is_active
        ORDER BY a.username
        """
    )


def _print_users(rows: list[asyncpg.Record]) -> None:
    if not rows:
        print(f"  (no accounts in {SCHEMA}.accounts)")
        return
    width = max(len(row["username"]) for row in rows)
    for row in rows:
        active = "" if row["is_active"] else "  [INACTIVE]"
        roles = ", ".join(row["roles"]) or "(no roles)"
        print(f"  {row['username']:<{width}}  ->  {roles}{active}")


async def _grant(
    conn: asyncpg.Connection, username: str, role_codes: list[str], apply: bool
) -> int:
    account = await conn.fetchrow(
        f"SELECT id, profile_id FROM {SCHEMA}.accounts WHERE username = $1", username
    )
    if account is None:
        raise SystemExit(f"error: no account named {username!r} in {SCHEMA}.accounts")
    profile_id = account["profile_id"]

    roles = await conn.fetch(
        f"SELECT id, code FROM {SCHEMA}.roles WHERE code = ANY($1::text[])", role_codes
    )
    found = {row["code"]: row["id"] for row in roles}
    missing = [code for code in role_codes if code not in found]
    if missing:
        raise SystemExit(
            f"error: role code(s) not seeded in {SCHEMA}.roles: {', '.join(missing)}. "
            f"Known roles: {', '.join(KNOWN_ROLES)}. Start users-service once so it seeds roles."
        )

    existing = {
        row["code"]
        for row in await conn.fetch(
            f"""
            SELECT r.code FROM {SCHEMA}.profile_roles pr
            JOIN {SCHEMA}.roles r ON r.id = pr.role_id
            WHERE pr.profile_id = $1
            """,
            profile_id,
        )
    }
    to_add = [code for code in role_codes if code not in existing]
    if not to_add:
        print(f"  {username}: already has {', '.join(role_codes)} -- nothing to do")
        return 0

    if not apply:
        print(f"  {username}: WOULD grant {', '.join(to_add)} (dry-run)")
        return 0

    async with conn.transaction():
        for code in to_add:
            await conn.execute(
                f"""
                INSERT INTO {SCHEMA}.profile_roles (profile_id, role_id)
                VALUES ($1, $2)
                ON CONFLICT ON CONSTRAINT uq_profile_roles_profile_role DO NOTHING
                """,
                profile_id,
                found[code],
            )
    print(f"  {username}: granted {', '.join(to_add)}")
    return len(to_add)


async def _run(args: argparse.Namespace) -> None:
    dsn = _asyncpg_dsn(args.database_url)
    conn = await asyncpg.connect(dsn)
    try:
        if args.grant:
            username, *role_codes = args.grant
            if not role_codes:
                raise SystemExit(
                    "error: --grant needs a username followed by one or more role codes"
                )
            print(
                f"{'APPLY' if args.apply else 'DRY-RUN'}: grant {', '.join(role_codes)} to {username}"
            )
            await _grant(conn, username, role_codes, args.apply)
            print()
        print(f"Current login accounts and roles in {SCHEMA}.accounts:")
        _print_users(await _list_users(conn))
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect/grant users-service roles")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Postgres DSN for the shared DB (default: $DATABASE_URL). "
        "postgresql:// or postgresql+asyncpg:// both accepted.",
    )
    parser.add_argument(
        "--grant",
        nargs="+",
        metavar="USERNAME ROLE",
        help="Grant role code(s) to a user, additive. E.g. --grant alekhin admin director",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Actually write (default: dry-run)"
    )
    args = parser.parse_args()
    if not args.database_url:
        parser.error("no database URL: pass --database-url or set DATABASE_URL")
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
