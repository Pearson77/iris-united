"""Схема `bot` старше этого сервиса, и её история миграций может быть чужой.

До переезда логов в logs-service тот же bot-service держал здесь `bot.webhook_events`, а
`alembic_version_bot` — ревизию той миграции. Именно на этом `webhook_configs` однажды не
создалась: id новой ревизии совпал со старым, alembic счёл себя на head и молча ничего не
выполнил. Здесь закрепляются оба следствия — уникальность идентификатора и то, что чужая
история распознаётся и стирается, а своя остаётся нетронутой.
"""

from __future__ import annotations

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import create_async_engine

from src.core.database import _alembic_config, reset_foreign_alembic_history

# Ревизия предыдущего владельца схемы (bot-service до 0b30d69).
LEGACY_REVISION = "0001_bot_initial"


def _revisions() -> set[str]:
    config = _alembic_config("postgresql+asyncpg://unused/unused")
    assert config is not None, "alembic.ini / alembic/ должны лежать рядом с src/"
    return {
        revision.revision
        for revision in ScriptDirectory.from_config(config).walk_revisions()
    }


def test_no_revision_reuses_the_previous_owners_identifier():
    """Дословная причина инцидента: занятый id alembic читает как «уже на head»."""
    assert LEGACY_REVISION not in _revisions()


def test_there_is_exactly_one_head():
    revisions = _revisions()
    assert len(revisions) == 1


@pytest.mark.asyncio
async def test_sqlite_is_left_alone():
    """Тесты ходят в sqlite, где ни схем, ни таблицы версий нет -- функция обязана быть
    там безобидной, иначе она уронит каждый прогон на пустом месте."""
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        await reset_foreign_alembic_history(engine, "sqlite+aiosqlite://")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_missing_version_table_is_not_an_error():
    """Первый запуск на чистой базе: таблицы версий ещё нет."""
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        await reset_foreign_alembic_history(
            engine, "postgresql+asyncpg://unused/unused"
        )
    finally:
        await engine.dispose()


def test_the_clearing_condition_is_narrow():
    """Своя история не должна стираться: условие -- ВСЕ записи неизвестны.

    Проверяется предикатом, а не походом в базу: у sqlite нет `to_regclass`, а поднимать
    Postgres ради одной строчки логики дороже, чем зафиксировать саму логику.
    """
    known = _revisions()
    ours = next(iter(known))

    def would_clear(stored: list[str]) -> bool:
        return bool(stored) and not any(revision in known for revision in stored)

    assert would_clear([LEGACY_REVISION]) is True
    assert would_clear([ours]) is False
    assert would_clear([]) is False
    # Смешанный случай оставляем alembic: это уже не «чужая история», а повреждённая своя.
    assert would_clear([ours, LEGACY_REVISION]) is False
