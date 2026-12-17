
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import PurePosixPath

import asyncpg
import httpx

DEFAULT_FILES_URL = "http://files-service:8050"


DEFAULT_SENDER_SCHEMA = "sender"


def _asyncpg_dsn(database_url: str) -> str:
    for prefix in (
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgresql+psycopg2://",
    ):
        if database_url.startswith(prefix):
            return "postgresql://" + database_url[len(prefix) :]
    return database_url


async def _resolve_schema(conn: asyncpg.Connection, requested: str) -> str:
    found = [
        row["table_schema"]
        for row in await conn.fetch(
            "SELECT table_schema FROM information_schema.tables WHERE table_name = 'broadcasts'"
        )
    ]
    if requested in found:
        return requested
    if not found:
        raise SystemExit(
            "ОШИБКА: таблица `broadcasts` не найдена ни в одной схеме этой базы. "
            "Проверьте --database-url: возможно, вы подключились не к той базе."
        )
    if len(found) == 1:
        print(
            f"note: `broadcasts` найдена в схеме «{found[0]}», а не «{requested}» -- использую её"
        )
        return found[0]
    raise SystemExit(
        f"ОШИБКА: `broadcasts` есть в нескольких схемах ({', '.join(sorted(found))}), "
        f"но не в «{requested}». Укажите нужную явно через --schema."
    )


async def _fetch_pending(conn: asyncpg.Connection, schema: str) -> list[asyncpg.Record]:
    return await conn.fetch(
        f"""
        SELECT id, attachment_object_key, attachment_filename,
               attachment_content_type, attachment_size
        FROM "{schema}".broadcasts
        WHERE attachment_object_key IS NOT NULL
          AND attachment_object_key <> ''
          AND attachment_file_id IS NULL
        ORDER BY id
        """
    )


async def _register(
    client: httpx.AsyncClient, files_url: str, token: str, row: asyncpg.Record
) -> int:
    object_key = row["attachment_object_key"]
    payload = {
        "object_key": object_key,
        "original_filename": row["attachment_filename"]
        or PurePosixPath(object_key).name,
        "content_type": row["attachment_content_type"] or "application/octet-stream",
        "size_bytes": int(row["attachment_size"] or 0),
        "category": "broadcast",
        "owner_service": "sender",
    }
    headers = {"X-Internal-Token": token} if token else {}
    try:
        response = await client.post(
            f"{files_url.rstrip('/')}/internal/files/register",
            json=payload,
            headers=headers,
        )
    except httpx.ConnectError as exc:
        raise SystemExit(
            f"ОШИБКА: не удалось подключиться к files-service по адресу {files_url}. "
            "Порт 8050 не опубликован на хосте: запустите скрипт внутри compose-сети "
            "и используйте http://files-service:8050."
        ) from exc
    if response.status_code >= 300:
        raise RuntimeError(
            f"files-service register failed for broadcast {row['id']} "
            f"({object_key}): {response.status_code} {response.text}"
        )
    return int(response.json()["id"])


async def _run(
    database_url: str, files_url: str, token: str, schema: str, apply: bool
) -> None:
    conn = await asyncpg.connect(_asyncpg_dsn(database_url))
    prefix = "APPLY" if apply else "DRY-RUN"
    try:
        schema = await _resolve_schema(conn, schema)
        pending = await _fetch_pending(conn, schema)
        print(f"broadcasts with an attachment but no file id: {len(pending)}")
        if not pending:
            print("Nothing to do.")
            return

        for row in pending:
            print(f"  [{prefix}] broadcast {row['id']}: {row['attachment_object_key']}")

        if not apply:
            print(
                "\nDry-run complete. Re-run with --apply to register the files and write the ids."
            )
            return

        registered: list[tuple[int, int]] = []
        async with httpx.AsyncClient(timeout=60) as client:
            for row in pending:
                file_id = await _register(client, files_url, token, row)
                registered.append((row["id"], file_id))

        async with conn.transaction():
            await conn.executemany(
                f'UPDATE "{schema}".broadcasts SET attachment_file_id = $2 WHERE id = $1',
                registered,
            )
        print(f"\nDone. Registered and linked {len(registered)} attachment(s).")
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Register existing broadcast attachments with files-service"
    )
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument(
        "--files-url",
        default=os.environ.get("FILES_SERVICE_INTERNAL_URL", DEFAULT_FILES_URL),
        help="base URL of files-service (default: %(default)s)",
    )
    parser.add_argument(
        "--internal-token", default=os.environ.get("INTERNAL_SERVICE_TOKEN", "")
    )
    parser.add_argument(
        "--schema",
        default=os.environ.get("SENDER_DB_SCHEMA", DEFAULT_SENDER_SCHEMA),
        help="Postgres schema holding `broadcasts` (default: %(default)s)",
    )
    parser.add_argument(
        "--apply", action="store_true", help="commit changes (default: dry-run)"
    )
    args = parser.parse_args()

    if not args.database_url:
        parser.error("--database-url (or DATABASE_URL) is required")

    asyncio.run(
        _run(
            args.database_url,
            args.files_url,
            args.internal_token,
            args.schema,
            args.apply,
        )
    )


if __name__ == "__main__":
    main()
