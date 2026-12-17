
from __future__ import annotations

import argparse
import asyncio
import sys

import asyncpg


def _asyncpg_dsn(url: str) -> str:
    if "+" in url.split("://", 1)[0]:
        return "postgresql://" + url.split("://", 1)[1]
    return url


SENDER_TABLES: list[tuple[str, list[str], str | None]] = [
    ("roles", ["id", "name", "created_at"], "id"),
    (
        "employees",
        [
            "id",
            "max_user_id",
            "full_name",
            "surname",
            "first_name",
            "patronymic",
            "created_at",
            "updated_at",
        ],
        "id",
    ),
    ("employee_roles", ["employee_id", "role_id"], None),
    ("conversations", ["id", "name", "max_chat_id", "created_at"], "id"),
    ("conversation_members", ["conversation_id", "employee_id"], None),
    (
        "broadcasts",
        [
            "id",
            "title",
            "content",
            "status",
            "scheduled_at",
            "sent_at",
            "queued_at",
            "cancelled_at",
            "failed_at",
            "created_at",
            "created_by",
            "dispatch_task_id",
            "dispatch_error",
            "attachment_type",
            "attachment_object_key",
            "attachment_filename",
            "attachment_content_type",
            "attachment_size",
        ],
        "id",
    ),
    ("broadcast_targets", ["id", "broadcast_id", "target_type", "target_id"], "id"),
    (
        "broadcast_buttons",
        [
            "id",
            "broadcast_id",
            "text",
            "payload",
            "notification",
            "reply_text",
            "row",
            "position",
            "sort_order",
        ],
        "id",
    ),
    (
        "broadcast_button_responses",
        ["id", "broadcast_id", "button_id", "employee_id", "payload", "created_at"],
        "id",
    ),
    (
        "broadcast_log",
        [
            "id",
            "broadcast_id",
            "employee_id",
            "target_type",
            "target_id",
            "status",
            "error",
            "max_message_id",
            "message_edited_at",
            "message_revoked_at",
            "sent_at",
        ],
        "id",
    ),
    (
        "broadcast_delivery_plan",
        [
            "id",
            "broadcast_id",
            "recipient_key",
            "recipient_type",
            "employee_id",
            "conversation_id",
            "recipient_name",
            "recipient_address",
            "sources",
            "status",
            "error",
            "max_message_id",
            "planned_at",
            "queued_at",
            "sent_at",
            "failed_at",
        ],
        "id",
    ),
    (
        "action_logs",
        [
            "id",
            "created_at",
            "actor_type",
            "actor_id",
            "actor_name",
            "action",
            "entity_type",
            "entity_id",
            "summary",
            "details_json",
        ],
        "id",
    ),
]

ADMIN_USERS_COLUMNS = [
    "id",
    "username",
    "password_hash",
    "is_superuser",
    "is_active",
    "created_at",
    "updated_at",
]


async def existing_source_columns(
    source: asyncpg.Connection, table: str, wanted: list[str]
) -> list[str]:
    rows = await source.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=$1",
        table,
    )
    present = {r["column_name"] for r in rows}
    missing = [c for c in wanted if c not in present]
    if missing:
        print(f"  (source public.{table} is missing columns {missing}, skipping them)")
    return [c for c in wanted if c in present]


async def copy_table(
    source: asyncpg.Connection,
    target: asyncpg.Connection,
    table: str,
    columns: list[str],
    pk: str | None,
    *,
    dry_run: bool,
) -> int:
    has_table = await source.fetchval(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=$1)",
        table,
    )
    if not has_table:
        print(
            f"  (source public.{table} does not exist -- this feature postdates this priem_send_db, skipping)"
        )
        return 0
    columns = await existing_source_columns(source, table, columns)
    column_list = ", ".join(columns)
    rows = await source.fetch(f"SELECT {column_list} FROM public.{table}")
    if dry_run:
        return len(rows)
    if not rows:
        return 0
    placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
    insert_sql = f"INSERT INTO sender.{table} ({column_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"
    await target.executemany(
        insert_sql, [tuple(row[c] for c in columns) for row in rows]
    )
    if pk:
        await target.execute(
            f"SELECT setval(pg_get_serial_sequence('sender.{table}', '{pk}'), "
            f"GREATEST((SELECT COALESCE(MAX({pk}), 1) FROM sender.{table}), 1))"
        )
    return len(rows)


async def copy_admin_users(
    source: asyncpg.Connection, target: asyncpg.Connection, *, dry_run: bool
) -> int:
    has_table = await source.fetchval(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='admin_users')"
    )
    if not has_table:
        return 0
    rows = await source.fetch(
        f"SELECT {', '.join(ADMIN_USERS_COLUMNS)} FROM public.admin_users"
    )
    if dry_run:
        return len(rows)
    if not rows:
        return 0

    superuser_role_id = await target.fetchval(
        "SELECT id FROM auth.roles WHERE code = 'superuser'"
    )
    if superuser_role_id is None:
        raise RuntimeError(
            "auth.roles has no 'superuser' row -- start auth-service at least once "
            "(it seeds roles on startup) before running this migration."
        )

    for row in rows:
        user_id = await target.fetchval(
            """
            INSERT INTO auth.admin_users (username, password_hash, is_active, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (username) DO NOTHING
            RETURNING id
            """,
            row["username"],
            row["password_hash"],
            row["is_active"],
            row["created_at"],
            row["updated_at"],
        )
        if user_id is None:
            user_id = await target.fetchval(
                "SELECT id FROM auth.admin_users WHERE username = $1", row["username"]
            )
        if row["is_superuser"] and user_id is not None:
            await target.execute(
                """
                INSERT INTO auth.admin_user_roles (admin_user_id, role_id)
                VALUES ($1, $2)
                ON CONFLICT (admin_user_id, role_id) DO NOTHING
                """,
                user_id,
                superuser_role_id,
            )
    return len(rows)


async def run(source_dsn: str, target_dsn: str, *, dry_run: bool) -> None:
    source = await asyncpg.connect(_asyncpg_dsn(source_dsn))
    target = await asyncpg.connect(_asyncpg_dsn(target_dsn))
    try:
        if not dry_run:
            await target.execute('CREATE SCHEMA IF NOT EXISTS "sender"')
            await target.execute('CREATE SCHEMA IF NOT EXISTS "auth"')

        print(
            f"{'DRY RUN — no writes' if dry_run else 'APPLYING'}: {source_dsn} -> {target_dsn}\n"
        )

        total = 0
        for table, columns, pk in SENDER_TABLES:
            count = await copy_table(
                source, target, table, columns, pk, dry_run=dry_run
            )
            total += count
            print(f"  sender.{table:<32} {count:>6} rows")

        admin_count = await copy_admin_users(source, target, dry_run=dry_run)
        print(
            f"  auth.admin_users{'':<24} {admin_count:>6} rows (is_superuser=true -> auth.admin_user_roles)"
        )

        print(
            f"\nTotal rows {'that would be' if dry_run else ''} copied: {total + admin_count}"
        )
        if dry_run:
            print("\nRe-run with --apply to actually write to the target database.")
    finally:
        await source.close()
        await target.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--source", required=True, help="postgresql://... DSN for the old priem_send_db"
    )
    parser.add_argument(
        "--target",
        required=True,
        help="postgresql://... DSN of the sender-service database",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually write to --target (default is a dry run)",
    )
    args = parser.parse_args()

    try:
        asyncio.run(run(args.source, args.target, dry_run=not args.apply))
    except Exception as exc:  # noqa: BLE001
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
