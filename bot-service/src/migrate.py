from __future__ import annotations

import asyncio

from src.config import get_settings
from src.core.database import Database, reset_foreign_alembic_history, upgrade_schema


async def migrate() -> None:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required for schema migration")
    database = Database(settings.database_url)
    try:
        await reset_foreign_alembic_history(database.engine, settings.database_url)
        await upgrade_schema(settings.database_url)
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(migrate())
