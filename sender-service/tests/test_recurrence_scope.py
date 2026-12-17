"""Область видимости шаблонов рассылок.

Раньше её не было вовсе: вкладка «Все шаблоны» проверяла право на чужие рассылки
и после этого отдавала расписания всего института. Видимость шаблона определяет
его рассылка — у них общая область, потому что порознь шаблон показывал бы то,
чего человек не может открыть.
"""

import pytest

from src.repositories.broadcast_recurrence_repository import (
    BroadcastRecurrenceRepository,
)
from src.services.recurrence_service import RecurrenceService
from tests.conftest import FakeUsersClient, make_broadcast_service


async def _template(service, users, *, author_id: int, subdivision_ids: list[int]):
    """Заводит рассылку-шаблон конкретного автора и кафедры."""
    result = await service.create(
        title=f"Шаблон {author_id}",
        content="Текст",
        target_type="all_employees",
        target_ids=[],
        scheduled_at=None,
        buttons=[],
        created_by=f"user{author_id}",
        created_by_id=author_id,
        author_subdivision_ids=subdivision_ids,
    )
    return result["id"]


async def _seed(db_session):
    users = FakeUsersClient(db_session)
    broadcasts = make_broadcast_service(db_session, None, users_client=users)
    recurrences = RecurrenceService(BroadcastRecurrenceRepository(db_session))

    mine = await _template(broadcasts, users, author_id=10, subdivision_ids=[5])
    colleague = await _template(broadcasts, users, author_id=11, subdivision_ids=[5])
    foreign = await _template(broadcasts, users, author_id=12, subdivision_ids=[6])
    for broadcast_id, author in ((mine, 10), (colleague, 11), (foreign, 12)):
        await recurrences.create(
            broadcast_id=broadcast_id,
            frequency="daily",
            run_time="09:00",
            created_by=f"user{author}",
            created_by_id=author,
        )
    return recurrences, {"mine": mine, "colleague": colleague, "foreign": foreign}


def _titles(items):
    return sorted(item["broadcast_title"] for item in items)


@pytest.mark.asyncio
async def test_global_reader_sees_every_template(db_session):
    service, _ids = await _seed(db_session)
    items = await service.list(scope_author_id=None, scope_subdivision_ids=None)
    assert _titles(items) == ["Шаблон 10", "Шаблон 11", "Шаблон 12"]


@pytest.mark.asyncio
async def test_unit_reader_stops_at_his_department(db_session):
    """Это и была утечка: соседняя кафедра в «Все шаблоны» попадать не должна."""
    service, _ids = await _seed(db_session)
    items = await service.list(scope_author_id=10, scope_subdivision_ids={5})
    assert _titles(items) == ["Шаблон 10", "Шаблон 11"]


@pytest.mark.asyncio
async def test_own_scope_sees_only_his_own_template(db_session):
    service, _ids = await _seed(db_session)
    items = await service.list(scope_author_id=10, scope_subdivision_ids=set())
    assert _titles(items) == ["Шаблон 10"]


@pytest.mark.asyncio
async def test_author_filter_still_narrows_inside_the_scope(db_session):
    service, _ids = await _seed(db_session)
    items = await service.list(
        author_id=11, scope_author_id=10, scope_subdivision_ids={5}
    )
    assert _titles(items) == ["Шаблон 11"]
