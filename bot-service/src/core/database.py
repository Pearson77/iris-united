from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from src.db.models import SCHEMA, VERSION_TABLE, Base

logger = logging.getLogger(__name__)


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


async def reset_foreign_alembic_history(engine: AsyncEngine, database_url: str) -> None:
    """Сбросить историю миграций схемы `bot`, если она осталась от другого сервиса.

    Схема `bot` пережила предыдущего владельца: до переезда логов в logs-service этот же
    сервис держал здесь `bot.webhook_events`, и в `alembic_version_bot` осталась ревизия
    той миграции. Alembic на такую запись реагирует одним из двух способов, и оба
    молчаливые: если id случайно совпал с нашим — считает, что мы уже на head, и не
    выполняет ничего (именно так `webhook_configs` однажды и не создалась); если не
    совпал — падает с «Can't locate revision».

    Поэтому: запись, целиком состоящая из неизвестных нам ревизий, — это чужая история, и
    она стирается. Сами таблицы не трогаются; наша миграция идемпотентна, так что
    повторный прогон на уже существующей таблице безвреден. Условие намеренно узкое:
    если хоть одна ревизия наша, история считается своей и alembic разбирается сам.
    """
    if engine.dialect.name != "postgresql":
        return
    config = _alembic_config(normalize_database_url(database_url))
    if config is None:
        return
    known = {
        revision.revision
        for revision in ScriptDirectory.from_config(config).walk_revisions()
    }

    async with engine.begin() as conn:
        exists = await conn.scalar(
            text("SELECT to_regclass(:name)"), {"name": f"{SCHEMA}.{VERSION_TABLE}"}
        )
        if not exists:
            return
        stored = list(
            (
                await conn.execute(
                    text(f'SELECT version_num FROM "{SCHEMA}"."{VERSION_TABLE}"')
                )
            ).scalars()
        )
        if not stored or any(revision in known for revision in stored):
            return
        logger.warning(
            "%s.%s holds revisions from another service (%s) -- clearing so this service's "
            "migrations can run",
            SCHEMA,
            VERSION_TABLE,
            ", ".join(stored),
        )
        await conn.execute(text(f'DELETE FROM "{SCHEMA}"."{VERSION_TABLE}"'))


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
