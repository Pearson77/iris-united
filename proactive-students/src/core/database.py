from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from src.db.models import SCHEMA, Base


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
        return _quote_unescaped_password_at(database_url)
    return database_url


def _quote_unescaped_password_at(database_url: str) -> str:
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
    return create_async_engine(
        url,
        future=True,
        pool_pre_ping=True,
        pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
        pool_timeout=float(os.getenv("DB_POOL_TIMEOUT", "10")),
        pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "1800")),
    )


async def create_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))
        else:
            await conn.run_sync(Base.metadata.create_all)
            from src.db.models import AchievementCategory
            from src.services.achievement_scoring import CATEGORIES
            from sqlalchemy import select
            existing = set((await conn.execute(select(AchievementCategory.code))).scalars())
            for position, (code, title, points) in enumerate(CATEGORIES):
                if code not in existing:
                    await conn.execute(AchievementCategory.__table__.insert().values(
                        code=code, title=title, description="", default_points=points, is_active=True, sort=position))


def _alembic_config(normalized_url: str) -> Config | None:
    root = Path(__file__).resolve().parents[2]
    alembic_ini = root / "alembic.ini"
    alembic_dir = root / "alembic"
    if not alembic_ini.exists() or not alembic_dir.exists():
        return None
    config = Config(str(alembic_ini))
    config.set_main_option("script_location", str(alembic_dir))
    config.set_main_option("sqlalchemy.url", normalized_url)
    return config


async def upgrade_schema(database_url: str) -> None:
    normalized_url = normalize_database_url(database_url)
    if normalized_url.startswith("sqlite://") or normalized_url.startswith(
        "sqlite+aiosqlite://"
    ):
        return
    config = _alembic_config(normalized_url)
    if config is None:
        return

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
