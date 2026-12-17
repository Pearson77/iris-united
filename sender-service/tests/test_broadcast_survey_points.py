"""Опрос за баллы «Инициативного студента».

Рассылка с `survey_points` — опрос: нажатие любой её кнопки-ответа приносит
студенту баллы. Начисляет proactive-students; здесь проверяется, что рассылка
хранит баллы, кто вправе их назначить и что о нажатии ему сообщают.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException

from src.api.authorization import SenderContext
from src.api.routers.broadcasts import _require_survey_points_right
from src.db.models import Broadcast, BroadcastButton
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.broadcast_service import normalize_survey_points
from src.services.callback_handler import CallbackHandler
from src.services.proactive_client import ProactiveClient
from tests.conftest import make_broadcast_service

ANSWER = {"text": "Да", "kind": "callback", "reply_text": "Спасибо"}
LINK = {"text": "Сайт", "kind": "link", "url": "https://example.org"}


class DummyClient:
    async def answer_callback(self, callback_id, notification=None, message=None):
        return None


    async def send_message(self, target, text, attachments=None, keyboard=None):
        return [{"message_id":1}]


class StubUsersClient:
    async def get_profile_by_messenger(self, user_id, *, channel="max", strict=False):
        return {"profile_id": 501, "full_name": "Иванов Иван Иванович"}


class RecordingProactive:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def survey_answer_result(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        return {"status":"awarded", "points":kwargs["points"]}


async def _create(service, **kwargs):
    return await service.create(
        title=kwargs.pop("title", "Как прошла неделя?"),
        content="Выберите вариант",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=kwargs.pop("buttons", [ANSWER]),
        created_by="admin",
        **kwargs,
    )


def test_points_are_normalized():
    assert normalize_survey_points(None) is None
    assert normalize_survey_points(0) is None
    assert normalize_survey_points("5") == 5
    for bad in (-1, 101, "много"):
        with pytest.raises(ValueError):
            normalize_survey_points(bad)


@pytest.mark.asyncio
async def test_broadcast_keeps_survey_points(db_session):
    service = make_broadcast_service(db_session, DummyClient())
    created = await _create(service, survey_points=5)
    assert (await service.get(created["id"]))["survey_points"] == 5
    assert (await service.list())["items"][0]["survey_points"] == 5

    await service.update(broadcast_id=created["id"], survey_points=0)
    assert (await service.get(created["id"]))["survey_points"] is None

    plain = await _create(service)
    assert (await service.get(plain["id"]))["survey_points"] is None


@pytest.mark.asyncio
async def test_survey_needs_an_answer_button(db_session):
    service = make_broadcast_service(db_session, DummyClient())
    with pytest.raises(ValueError, match="вариант ответа"):
        await _create(service, survey_points=5, buttons=[LINK])
    created = await _create(service, survey_points=5)
    with pytest.raises(ValueError, match="вариант ответа"):
        await service.update(broadcast_id=created["id"], buttons=[LINK])


@pytest.mark.asyncio
async def test_duplicate_keeps_points_only_for_those_allowed(db_session):
    service = make_broadcast_service(db_session, DummyClient())
    created = await _create(service, survey_points=5)
    kept = await service.duplicate(created["id"], created_by="deputy", created_by_id=20)
    dropped = await service.duplicate(
        created["id"], created_by="curator", created_by_id=30, keep_survey_points=False
    )
    assert (await service.get(kept["id"]))["survey_points"] == 5
    assert (await service.get(dropped["id"]))["survey_points"] is None


def test_only_points_awarders_may_set_survey_points():
    curator = SenderContext(actor_id=30, permissions={"broadcasts.create.curated"})
    deputy = SenderContext(
        actor_id=20,
        permissions={"broadcasts.create.global", "proactive.achievements.review.global"},
    )
    admin = SenderContext(actor_id=1, permissions={"system.admin"})
    with pytest.raises(HTTPException) as denied:
        _require_survey_points_right(curator, 5)
    assert denied.value.status_code == 403
    _require_survey_points_right(curator, None)
    _require_survey_points_right(deputy, 5)
    _require_survey_points_right(admin, 5)


async def _broadcast_with_button(db_session, survey_points):
    broadcast = Broadcast(
        title="Опрос недели",
        content="?",
        status="sent",
        created_by="admin",
        survey_points=survey_points,
    )
    db_session.add(broadcast)
    await db_session.flush()
    db_session.add(
        BroadcastButton(
            broadcast_id=broadcast.id,
            text="Да",
            payload=f"poll:{broadcast.id}",
            row=0,
            position=0,
            sort_order=0,
        )
    )
    await db_session.commit()
    return broadcast


def _handler(db_session, proactive):
    return CallbackHandler(
        BroadcastRepository(db_session),
        EmployeeRepository(db_session),
        client=DummyClient(),
        session=db_session,
        users_client=StubUsersClient(),
        proactive_client=proactive,
    )


@pytest.mark.asyncio
async def test_answer_to_points_survey_is_reported(db_session):
    broadcast = await _broadcast_with_button(db_session, 7)
    proactive = RecordingProactive()
    result = await _handler(db_session, proactive).handle_webhook(
        42, f"poll:{broadcast.id}", callback_id="cb-1"
    )
    assert result["status"] == "handled"
    assert proactive.calls == [
        {"broadcast_id": broadcast.id, "profile_id": 501, "points": 7, "title": "Опрос недели"}
    ]


@pytest.mark.asyncio
async def test_answer_to_plain_broadcast_is_not_reported(db_session):
    broadcast = await _broadcast_with_button(db_session, None)
    proactive = RecordingProactive()
    await _handler(db_session, proactive).handle_webhook(42, f"poll:{broadcast.id}")
    assert proactive.calls == []


@pytest.mark.asyncio
async def test_proactive_client_posts_the_answer_and_survives_failures():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "awarded", "points": 7})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ProactiveClient("http://proactive:8100", "secret", client=http)
        assert await client.survey_answer(
            broadcast_id=9, profile_id=501, points=7, title="Опрос"
        )
    assert seen[0].url.path == "/internal/surveys/9/answers"
    assert seen[0].headers["X-Internal-Token"] == "secret"

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(broken)) as http:
        client = ProactiveClient("http://proactive:8100", "secret", client=http)
        assert not await client.survey_answer(
            broadcast_id=9, profile_id=501, points=7, title="Опрос"
        )
    assert not await ProactiveClient("", "").survey_answer(
        broadcast_id=9, profile_id=501, points=7, title="Опрос"
    )
