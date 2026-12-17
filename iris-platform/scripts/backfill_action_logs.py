
from __future__ import annotations

import argparse
import asyncio
import os

import asyncpg


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    if "+" in scheme:
        return "postgresql://" + rest
    return url


INSERT_SELECT = """
INSERT INTO auth.action_logs
    (created_at, service, actor_type, actor_id, actor_name, action, entity_type, entity_id, summary, details_json)
SELECT created_at, 'sender', actor_type, actor_id, actor_name, action, entity_type, entity_id, summary, details_json
FROM sender.action_logs
ORDER BY id
"""


async def _run(args: argparse.Namespace) -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(args.database_url))
    try:
        already = await conn.fetchval(
            "SELECT COUNT(*) FROM auth.action_logs WHERE service = 'sender'"
        )
        source = await conn.fetchval("SELECT COUNT(*) FROM sender.action_logs")
        print(f"sender.action_logs rows: {source}")
        print(f"auth.action_logs rows already tagged service='sender': {already}")

        if already:
            raise SystemExit(
                "refusing to backfill: auth.action_logs already has service='sender' rows "
                "(looks already backfilled). Delete them first to force a re-run."
            )
        if not source:
            print("nothing to copy.")
            return
        if not args.apply:
            print(
                f"DRY-RUN: would copy {source} rows into auth.action_logs (pass --apply to write)."
            )
            return

        async with conn.transaction():
            await conn.execute(INSERT_SELECT)
        copied = await conn.fetchval(
            "SELECT COUNT(*) FROM auth.action_logs WHERE service = 'sender'"
        )
        print(f"APPLY: copied {copied} rows into auth.action_logs.")
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill sender.action_logs into auth.action_logs"
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Postgres DSN for the shared DB (default: $DATABASE_URL).",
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
