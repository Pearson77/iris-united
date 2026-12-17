"""Разбор заявок в админ-панели: права, решения и судьба уведомления.

Одобрение делает две вещи в разных сервисах: заводит профиль в users-service и
доигрывает разговор в мессенджере. Порядок между ними и есть главное, что здесь
проверяется — решение должно пережить и молчащий users-service, и недоставленное
сообщение, и вторую вкладку админки.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.api.dependencies import get_registration_request_service
from src.core.database import make_engine
from src.db.models import (
    REGISTRATION_REQUEST_APPROVED,
    REGISTRATION_REQUEST_PENDING,
    REGISTRATION_REQUEST_REJECTED,
    REGISTRATION_RESOLUTION_ALREADY,
    REGISTRATION_RESOLUTION_CREATED,
    REGISTRATION_RESOLUTION_LINKED,
    Base,
    RegistrationRequest,
)
from src.main import app
from src.services.channels import CHANNEL_MAX, ChannelRegistry
from src.services.registration_request_service import RegistrationRequestService
from src.services.users_client import UsersServiceError

DECIDE = {"X-User-Permissions": "accounts.manage.global", "X-User-Id": "1", "X-User-Name": "admin"}
VIEW_ONLY = {"X-User-Permissions": "profiles.update.unit"}
UNRELATED = {"X-User-Permissions": "broadcasts.manage.global"}


class FakeMaxClient:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.messages.append({"target": target, "text": text})
        return [{"message": {"body": {"mid": "m1"}}}]

    async def answer_callback(self, callback_id, notification=None, message=None):
        return None


class FakeUsersClient:
    def __init__(self, result=None, error=False) -> None:
        self.result = result or {}
        self.error = error
        self.calls: list[dict] = []

    async def registration_approve(self, body):
        self.calls.append(body)
        if self.error:
            raise UsersServiceError("users-service недоступен")
        return self.result

    async def resolve_audience(self, items, actor_id=None, *, system_context=False):
        return {"recipients": []}


class FakeBot:
    """Бот в этих тестах отвечает за одно: дошло сообщение или нет."""

    def __init__(self, *, delivers=True) -> None:
        self.delivers = delivers
        self.texts: list[str] = []
        self.surveys: list[int] = []

    async def complete_registration(self, user_id, profile_id, *, text):
        self.texts.append(text)
        self.surveys.append(profile_id)
        return {"status": "ok" if self.delivers else "error"}

    async def send(self, target, text):
        self.texts.append(text)
        return self.delivers


APPROVED = {
    "status": "ok",
    "created": True,
    "profile_id": 77,
    "profile": {"full_name": "Петров Пётр Петрович"},
    "study_group_title": "ИКБО-01-24",
}


@pytest.fixture(scope="module")
def http():
    """Поднимает приложение один раз на модуль.

    Старт стоит несколько секунд (Redis и хранилище пробуются по-настоящему), а
    состояние между тестами разводит не он, а подменённая служба заявок со своей
    базой в памяти.
    """
    with TestClient(app) as client:
        yield client


@pytest_asyncio.fixture
async def api(http):
    """Выдаёт заявкам собственную базу и подменяет их службу в приложении."""
    engine = make_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    session = session_factory()
    users = FakeUsersClient()
    bot = FakeBot()
    service = RegistrationRequestService(
        session, users, ChannelRegistry.max_only(FakeMaxClient())
    )
    service.bot_factory = lambda channel: bot

    app.dependency_overrides[get_registration_request_service] = lambda: service
    yield http, service, users, bot, session
    app.dependency_overrides.pop(get_registration_request_service, None)
    await session.close()
    await engine.dispose()


async def _seed(session, **overrides) -> RegistrationRequest:
    payload = {
        "channel": CHANNEL_MAX,
        "messenger_user_id": 555,
        "messenger_name": "Петя П.",
        "claimed_full_name": "Петров Пётр Петрович",
        "surname": "Петров",
        "first_name": "Пётр",
        "patronymic": "Петрович",
        "group_query": "икбо 01 24",
        "study_group_id": 12,
        "study_group_title": "ИКБО-01-24",
    }
    payload.update(overrides)
    request = RegistrationRequest(**payload)
    session.add(request)
    await session.commit()
    return request


# --- права ---------------------------------------------------------------------------------


def test_listing_requires_authorization(api):
    client, *_ = api
    assert client.get("/api/sender/registration-requests").status_code == 401


def test_an_unrelated_grant_does_not_open_the_section(api):
    client, *_ = api
    response = client.get("/api/sender/registration-requests", headers=UNRELATED)
    assert response.status_code == 403


def test_people_management_may_read_requests(api):
    client, *_ = api
    response = client.get("/api/sender/registration-requests", headers=VIEW_ONLY)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_reading_does_not_allow_deciding(api):
    client, _service, _users, _bot, session = api
    request = await _seed(session)

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/reject",
        json={"reason": "нет"},
        headers=VIEW_ONLY,
    )

    # Одобрение и отказ заводят человека в системе, поэтому право глобальное.
    assert response.status_code == 403


# --- список --------------------------------------------------------------------------------


def test_empty_list_is_a_successful_collection(api):
    client, *_ = api

    response = client.get(
        "/api/sender/registration-requests?status=pending", headers=DECIDE
    )

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "pending_count": 0}


@pytest.mark.asyncio
async def test_list_filters_by_status_and_counts_pending(api):
    client, _service, _users, _bot, session = api
    await _seed(session)
    await _seed(
        session,
        messenger_user_id=556,
        status=REGISTRATION_REQUEST_REJECTED,
    )

    every = client.get("/api/sender/registration-requests", headers=DECIDE).json()
    pending = client.get(
        "/api/sender/registration-requests?status=pending", headers=DECIDE
    ).json()

    assert every["total"] == 2
    assert pending["total"] == 1
    # Счётчик отвечает на «сколько ещё разбирать», а не «сколько видно на экране».
    assert every["pending_count"] == 1
    assert pending["pending_count"] == 1


@pytest.mark.asyncio
async def test_messenger_id_is_serialized_as_a_string(api):
    client, _service, _users, _bot, session = api
    await _seed(session, messenger_user_id=9007199254740999)

    items = client.get("/api/sender/registration-requests", headers=DECIDE).json()["items"]

    # BIGINT больше 2^53 округлился бы в JS Number, и идентификатор стал бы чужим.
    assert items[0]["messenger_user_id"] == "9007199254740999"


def test_an_unknown_status_is_refused(api):
    client, *_ = api
    response = client.get(
        "/api/sender/registration-requests?status=whatever", headers=DECIDE
    )
    assert response.status_code == 400


# --- одобрение -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approve_creates_a_profile_and_finishes_the_conversation(api):
    client, _service, users, bot, session = api
    users.result = APPROVED
    request = await _seed(session)

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    )

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == REGISTRATION_REQUEST_APPROVED
    assert body["resolution"] == REGISTRATION_RESOLUTION_CREATED
    assert body["profile_id"] == 77
    assert body["notified"] is True
    assert body["decided_by_name"] == "admin"
    # Человека доводим до конца ровно так же, как после обычной привязки.
    assert bot.surveys == [77]
    assert "заявка одобрена" in bot.texts[-1]


@pytest.mark.asyncio
async def test_approve_passes_the_admin_corrections_through(api):
    client, _service, users, _bot, session = api
    users.result = APPROVED
    request = await _seed(session)

    client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={
            "surname": "Петрова",
            "study_group_id": 99,
            "funding_type": "contract",
            "personal_number": "24У0123",
        },
        headers=DECIDE,
    )

    call = users.calls[-1]
    assert call["surname"] == "Петрова"
    # Незаполненные поля берутся из заявки, а не затирают её пустотой.
    assert call["first_name"] == "Пётр"
    assert call["study_group_id"] == 99
    assert call["funding_type"] == "contract"
    assert call["personal_number"] == "24У0123"
    assert call["actor_name"] == "admin"


@pytest.mark.asyncio
async def test_approve_can_link_an_existing_profile(api):
    client, _service, users, _bot, session = api
    users.result = {**APPROVED, "created": False}
    request = await _seed(session)

    body = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={"profile_id": 42},
        headers=DECIDE,
    ).json()

    assert users.calls[-1]["profile_id"] == 42
    assert body["resolution"] == REGISTRATION_RESOLUTION_LINKED


@pytest.mark.asyncio
async def test_approve_without_a_group_is_refused(api):
    client, _service, users, _bot, session = api
    request = await _seed(session, study_group_id=None, study_group_title="")

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    )

    # Студент без группы не попадёт ни в рассылку по курсу, ни в область куратора.
    assert response.status_code == 400
    assert users.calls == []


@pytest.mark.asyncio
async def test_linking_an_existing_profile_needs_no_group(api):
    client, _service, users, _bot, session = api
    users.result = {**APPROVED, "created": False}
    request = await _seed(session, study_group_id=None, study_group_title="")

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={"profile_id": 42},
        headers=DECIDE,
    )

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_a_person_who_registered_meanwhile_closes_the_request_quietly(api):
    client, _service, users, bot, session = api
    users.result = {
        "status": "conflict",
        "reason": "messenger_id_in_use",
        "profile_id": 88,
        "full_name": "Петров Пётр Петрович",
    }
    request = await _seed(session)

    body = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    ).json()

    assert body["resolution"] == REGISTRATION_RESOLUTION_ALREADY
    assert body["profile_id"] == 88
    # Приветствие он уже получил — второе только сбило бы с толку.
    assert bot.texts == []


@pytest.mark.asyncio
async def test_a_refusal_from_users_service_keeps_the_request_pending(api):
    client, _service, users, _bot, session = api
    users.result = {"status": "ineligible"}
    request = await _seed(session)

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={"profile_id": 42},
        headers=DECIDE,
    )

    assert response.status_code == 409
    assert "не студенческий" in response.json()["detail"]
    await session.refresh(request)
    assert request.status == REGISTRATION_REQUEST_PENDING


@pytest.mark.asyncio
async def test_an_unreachable_users_service_keeps_the_request_pending(api):
    client, _service, users, _bot, session = api
    users.error = True
    request = await _seed(session)

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    )

    # Повтор безопасен: заявка осталась ожидающей, профиля не появилось.
    assert response.status_code == 502
    await session.refresh(request)
    assert request.status == REGISTRATION_REQUEST_PENDING


@pytest.mark.asyncio
async def test_a_second_decision_is_refused(api):
    client, _service, users, _bot, session = api
    users.result = APPROVED
    request = await _seed(session)
    client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    )

    again = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    )

    # Две вкладки админки одинаково нажмут «Одобрить».
    assert again.status_code == 409


def test_deciding_a_missing_request_is_a_404(api):
    client, *_ = api
    response = client.post(
        "/api/sender/registration-requests/404/approve", json={}, headers=DECIDE
    )
    assert response.status_code == 404


# --- недоставленное уведомление -------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_lost_message_does_not_lose_the_decision(api):
    client, service, users, _bot, session = api
    users.result = APPROVED
    service.bot_factory = lambda channel: FakeBot(delivers=False)
    request = await _seed(session)

    body = client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    ).json()

    # Профиль уже создан, откатывать нечего: это состояние заявки, а не её провал.
    assert body["status"] == REGISTRATION_REQUEST_APPROVED
    assert body["notified"] is False
    assert body["notify_error"]


@pytest.mark.asyncio
async def test_notification_can_be_repeated(api):
    client, service, users, _bot, session = api
    users.result = APPROVED
    service.bot_factory = lambda channel: FakeBot(delivers=False)
    request = await _seed(session)
    client.post(
        f"/api/sender/registration-requests/{request.id}/approve",
        json={},
        headers=DECIDE,
    )
    working = FakeBot()
    service.bot_factory = lambda channel: working

    body = client.post(
        f"/api/sender/registration-requests/{request.id}/notify", headers=DECIDE
    ).json()

    assert body["notified"] is True
    assert body["notify_error"] == ""
    assert working.surveys == [77]


@pytest.mark.asyncio
async def test_a_pending_request_has_nothing_to_repeat(api):
    client, _service, _users, _bot, session = api
    request = await _seed(session)

    response = client.post(
        f"/api/sender/registration-requests/{request.id}/notify", headers=DECIDE
    )

    assert response.status_code == 409


# --- отказ ----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reject_delivers_the_reason_to_the_person(api):
    client, _service, _users, bot, session = api
    request = await _seed(session)

    body = client.post(
        f"/api/sender/registration-requests/{request.id}/reject",
        json={"reason": "не нашли вас в списках зачисленных"},
        headers=DECIDE,
    ).json()

    assert body["status"] == REGISTRATION_REQUEST_REJECTED
    assert body["notified"] is True
    assert "не нашли вас в списках зачисленных" in bot.texts[-1]


@pytest.mark.asyncio
async def test_reject_without_a_reason_omits_the_reason_block(api):
    client, _service, _users, bot, session = api
    request = await _seed(session)

    client.post(
        f"/api/sender/registration-requests/{request.id}/reject",
        json={},
        headers=DECIDE,
    )

    # «Причина:» без причины звучит грубее молчания.
    assert "Причина:" not in bot.texts[-1]


# --- карточка --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_card_points_at_the_conversation(api):
    client, _service, _users, _bot, session = api
    request = await _seed(session)

    body = client.get(
        f"/api/sender/registration-requests/{request.id}", headers=DECIDE
    ).json()

    assert body["claimed_full_name"] == "Петров Пётр Петрович"
    assert body["messenger_name"] == "Петя П."
    # Переписки в этой базе нет — важно, что поле есть и не ломает карточку.
    assert body["dialog_id"] is None
