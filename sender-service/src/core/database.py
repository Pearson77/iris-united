from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from alembic.config import Config
from sqlalchemy import event, inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from src.db.models import SCHEMA, Base

VERSION_TABLE = f"alembic_version_{SCHEMA}"


def normalize_database_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif database_url.startswith("postgresql+psycopg://"):
        database_url = database_url.replace(
            "postgresql+psycopg://", "postgresql+asyncpg://", 1
        )
    if database_url.startswith("postgresql+asyncpg://"):
        return quote_unescaped_password_at(database_url)
    return database_url


def quote_unescaped_password_at(database_url: str) -> str:
    prefix = "postgresql+asyncpg://"
    rest = database_url.removeprefix(prefix)
    authority, separator, path = rest.partition("/")
    if authority.count("@") <= 1 or ":" not in authority.rsplit("@", 1)[0]:
        return database_url
    auth, host = authority.rsplit("@", 1)
    username, password = auth.split(":", 1)
    return f"{prefix}{username}:{quote(password, safe='')}@{host}{separator}{path}"


def make_engine(database_url: str) -> AsyncEngine:
    url = normalize_database_url(database_url)
    if url.startswith("sqlite+aiosqlite://") or url.startswith("sqlite://"):
        engine = create_async_engine(url, future=True)
        return engine.execution_options(schema_translate_map={SCHEMA: None})
    if not url.startswith("postgresql+asyncpg://"):
        raise ValueError("DATABASE_URL must use postgresql+asyncpg or sqlite+aiosqlite")
    engine = create_async_engine(
        url,
        future=True,
        pool_pre_ping=True,
        pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
        pool_timeout=float(os.getenv("DB_POOL_TIMEOUT", "10")),
        pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "1800")),
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_search_path(dbapi_connection, _connection_record) -> None:  # noqa: ANN001

        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(f'SET search_path TO "{SCHEMA}", public')
        finally:
            cursor.close()

    return engine


async def create_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))
        await conn.run_sync(Base.metadata.create_all)


async def upgrade_schema(database_url: str) -> None:
    normalized_url = normalize_database_url(database_url)
    if normalized_url.startswith("sqlite://") or normalized_url.startswith(
        "sqlite+aiosqlite://"
    ):
        return

    async def has_alembic_version_table() -> bool:
        engine = make_engine(normalized_url)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(
                    lambda sync_connection: inspect(sync_connection).has_table(
                        VERSION_TABLE
                    )
                )
        finally:
            await engine.dispose()

    async def ensure_broadcast_runtime_columns() -> None:
        engine = make_engine(normalized_url)
        try:
            async with engine.begin() as connection:
                has_broadcasts = await connection.run_sync(
                    lambda sync_connection: inspect(sync_connection).has_table(
                        "broadcasts"
                    )
                )
                if not has_broadcasts:
                    return
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS attachment_type VARCHAR(20)"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS attachment_object_key VARCHAR(512)"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS attachment_file_id BIGINT"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS attachment_filename VARCHAR(255)"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS attachment_content_type VARCHAR(255)"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS attachment_size INTEGER"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS queued_at TIMESTAMP WITH TIME ZONE"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMP WITH TIME ZONE"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS failed_at TIMESTAMP WITH TIME ZONE"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS dispatch_task_id VARCHAR(255)"
                    )
                )
                await connection.execute(
                    text(
                        "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS dispatch_error TEXT"
                    )
                )
                has_broadcast_log = await connection.run_sync(
                    lambda sync_connection: inspect(sync_connection).has_table(
                        "broadcast_log"
                    )
                )
                if has_broadcast_log:
                    await connection.execute(
                        text(
                            "ALTER TABLE broadcast_log ADD COLUMN IF NOT EXISTS max_message_id VARCHAR(255)"
                        )
                    )
                    await connection.execute(
                        text(
                            "ALTER TABLE broadcast_log ADD COLUMN IF NOT EXISTS message_edited_at TIMESTAMP WITH TIME ZONE"
                        )
                    )
                    await connection.execute(
                        text(
                            "ALTER TABLE broadcast_log ADD COLUMN IF NOT EXISTS message_revoked_at TIMESTAMP WITH TIME ZONE"
                        )
                    )
        finally:
            await engine.dispose()

    await ensure_broadcast_runtime_columns()
    if not await has_alembic_version_table():
        return

    root = Path(__file__).resolve().parents[2]
    alembic_ini = root / "alembic.ini"
    alembic_dir = root / "alembic"
    if not alembic_ini.exists() or not alembic_dir.exists():
        return

    config = Config(str(alembic_ini))
    config.set_main_option("script_location", str(alembic_dir))
    config.set_main_option("sqlalchemy.url", normalized_url)

    import asyncio

    await asyncio.to_thread(command.upgrade, config, "heads")


class Database:
    def __init__(self, database_url: str) -> None:
        self.engine = make_engine(database_url)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def dispose(self) -> None:
        await self.engine.dispose()

    @asynccontextmanager
    async def session(self, readonly: bool = False) -> AsyncIterator[AsyncSession]:
        session = self.session_factory()
        try:
            yield session
            if not readonly:
                await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
