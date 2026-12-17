"""Проверка выбранной аудитории на зону доступа автора.

Порог типа аудитории (`require_broadcast_scope`) отвечает «можно ли вам вообще
рассылать по учебным группам», а эта проверка — «по этим ли». Без неё куратор
выбирал в конструкторе любую группу института: справочник структуры открыт ему
правом на просмотр, а разрешение аудитории лишний выбор молча отбрасывало — и
он видел выбранную группу с нулём получателей вместо отказа.
"""

import pytest
from fastapi import HTTPException

from src.api.authorization import SenderContext
from src.api.routers.broadcasts import _require_audience_targets_in_scope
from src.services.broadcast_service import BroadcastService
from src.services.users_client import UsersServiceError
from tests.conftest import FakeUsersClient, make_broadcast_service


class _SilentClient:
    """Ничего не отправляет: проверка области доступа до отправки не доходит."""

    async def send_message(self, target, text, attachments=None, keyboard=None):
        return {"body": {"mid": "mid"}}


def _context(*codes: str, actor_id: int | None = 7) -> SenderContext:
    return SenderContext(actor_id=actor_id, permissions=set(codes))


def _service(db_session, users) -> BroadcastService:
    return make_broadcast_service(db_session, _SilentClient(), users_client=users)


@pytest.mark.asyncio
async def test_foreign_study_group_is_refused(db_session):
    users = FakeUsersClient(db_session)
    users.audience_violations = ["Учебная группа «ИППО-01-21»"]
    service = _service(db_session, users)

    with pytest.raises(HTTPException) as exc:
        await _require_audience_targets_in_scope(
            None,
            "study_group",
            [42],
            _context("broadcasts.create.curated"),
            service,
        )

    assert exc.value.status_code == 403
    assert "ИППО-01-21" in exc.value.detail
    assert "вне вашей зоны доступа" in exc.value.detail
    # Область считается по автору запроса, а не по присланным идентификаторам.
    assert users.audience_checks == [(7, [{"type": "study_group", "ids": [42]}])]


@pytest.mark.asyncio
async def test_own_study_group_passes(db_session):
    users = FakeUsersClient(db_session)
    service = _service(db_session, users)

    await _require_audience_targets_in_scope(
        None, "study_group", [42], _context("broadcasts.create.curated"), service
    )

    assert users.audience_checks == [(7, [{"type": "study_group", "ids": [42]}])]


@pytest.mark.asyncio
async def test_long_list_of_violations_is_shortened(db_session):
    users = FakeUsersClient(db_session)
    users.audience_violations = [f"Учебная группа «Г-{n}»" for n in range(5)]
    service = _service(db_session, users)

    with pytest.raises(HTTPException) as exc:
        await _require_audience_targets_in_scope(
            None, "study_group", [1, 2, 3, 4, 5], _context("broadcasts.create.curated"), service
        )

    assert "и ещё 2" in exc.value.detail


@pytest.mark.asyncio
async def test_conversations_are_checked_elsewhere(db_session):
    """У бесед своя область — `chats.*`, и её считает отдельная проверка."""
    users = FakeUsersClient(db_session)
    users.audience_violations = ["Учебная группа «ИППО-01-21»"]
    service = _service(db_session, users)

    await _require_audience_targets_in_scope(
        [{"type": "conversation", "ids": [3]}],
        "",
        [],
        _context("broadcasts.create.curated"),
        service,
    )
    await _require_audience_targets_in_scope(
        None, "conversation", [3], _context("broadcasts.create.curated"), service
    )

    assert users.audience_checks == []


@pytest.mark.asyncio
async def test_admin_and_empty_selection_skip_the_check(db_session):
    users = FakeUsersClient(db_session)
    users.audience_violations = ["Учебная группа «ИППО-01-21»"]
    service = _service(db_session, users)

    await _require_audience_targets_in_scope(
        None, "study_group", [42], _context("system.admin"), service
    )
    # Массовая аудитория без идентификаторов проверяется порогом типа: конкретного
    # объекта, который мог бы оказаться чужим, в ней нет.
    await _require_audience_targets_in_scope(
        None, "all_students", [], _context("broadcasts.create.global"), service
    )

    assert users.audience_checks == []


@pytest.mark.asyncio
async def test_unavailable_users_service_does_not_open_the_audience(db_session):
    """Без области доступа проверить выбор нечем — значит, и пропускать нечего."""

    class BrokenUsersClient(FakeUsersClient):
        async def audience_scope_violations(self, items, actor_id=None):
            raise UsersServiceError("boom")

    service = _service(db_session, BrokenUsersClient(db_session))

    with pytest.raises(HTTPException) as exc:
        await _require_audience_targets_in_scope(
            None, "study_group", [42], _context("broadcasts.create.curated"), service
        )

    assert exc.value.status_code == 503
