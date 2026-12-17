from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import async_engine_from_config

from src.core.database import normalize_database_url
from src.db.models import SCHEMA, Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


VERSION_TABLE = f"alembic_version_{SCHEMA}"


def get_database_url() -> str:
    return os.getenv("DATABASE_URL") or config.get_main_option("sqlalchemy.url")


def ensure_schema(connection) -> None:
    """Создаёт схему сервиса до того, как её потребует сам Alembic.

    Таблицу версий Alembic держит внутри схемы сервиса и создаёт её **до**
    первой миграции — то есть до того, как отработает `CREATE SCHEMA` из
    `0001_proactive_initial`. На чистой базе это тупик: `schema "proactive" does not
    exist`, и подняться из него миграциями невозможно, потому что схему
    создаёт как раз миграция.

    У соседних сервисов проблема не проявлялась: их схемы (`users`, `files`,
    `sender`, …) завели при первичной настройке базы, задолго до Alembic. Новая
    схема упирается в это на первом же выкате.

    Идемпотентно: на каждом последующем `upgrade` это просто no-op.
    """
    if connection.dialect.name != "postgresql":
        return
    connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))


def do_run_migrations(connection) -> None:
    ensure_schema(connection)
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table=VERSION_TABLE,
        version_table_schema=SCHEMA,
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        version_table=VERSION_TABLE,
        version_table_schema=SCHEMA,
    )
    with context.begin_transaction():
        # То же, что и в online-режиме, но выписать DDL здесь можно только
        # самому: соединения нет. Без этой строки сгенерированный `--sql`
        # скрипт создавал бы таблицу версий в несуществующей схеме и не
        # применялся бы — ровно та же ловушка, только замеченная позже.
        context.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')
        context.run_migrations()


def run_migrations_online() -> None:
    url = normalize_database_url(get_database_url())
    configuration = config.get_section(config.config_ini_section)
    configuration["sqlalchemy.url"] = url
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async def run() -> None:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
            await connection.commit()

    asyncio.run(run())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
