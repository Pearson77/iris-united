from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.app_logger import ROUTING_KEY_ACTIONS, AppLogger, set_app_logger
from src.db.models import Broadcast, BroadcastButton, Employee
from src.main import app
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.callback_handler import CallbackHandler


class FakePublisher:

    def __init__(self) -> None:
        self.messages: list[tuple[str, dict]] = []

    def publish(self, routing_key, payload):
        self.messages.append((routing_key, payload))
        return True

    def actions(self) -> list[dict]:
        return [
            payload
            for routing_key, payload in self.messages
            if routing_key == ROUTING_KEY_ACTIONS
        ]


@pytest.fixture
def fake_logger():
    fake = FakePublisher()
    set_app_logger(AppLogger("sender", "amqp://rabbitmq", publisher=fake))
    try:
        yield fake
    finally:
        set_app_logger(None)


def test_employee_create_emits_action_to_rabbitmq(fake_logger):
    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "1",
                "X-User-Roles": "admin",
                "X-User-Permissions": "system.admin",
            }
        )

        assert client.get("/api/sender/admin/employees").status_code == 200

        created = client.post(
            "/api/sender/admin/employees",
            json={
                "full_name": "Иванов Иван Иванович",
                "max_user_id": 99123,
                "surname": "Иванов",
                "first_name": "Иван",
                "patronymic": "Иванович",
                "role_ids": [],
            },
        )
        assert created.status_code == 200

    actions = fake_logger.actions()
    assert any(
        a["action"] == "create"
        and a["entity_type"] == "employee"
        and a["actor_name"] == "admin"
        and a["service"] == "sender"
        for a in actions
    )


@pytest.mark.asyncio
async def test_callback_click_emits_action_to_rabbitmq(db_session, fake_logger):
    employee = Employee(
        max_user_id=99124,
        full_name="Петров Петр Петрович",
        surname="Петров",
        first_name="Петр",
        patronymic="Петрович",
    )
    broadcast = Broadcast(
        title="Test", content="Hello", status="draft", created_by="admin"
    )
    db_session.add_all([employee, broadcast])
    await db_session.flush()
    button = BroadcastButton(
        broadcast_id=broadcast.id,
        text="Кнопка",
        payload="payload:test:99124",
        notification="",
        reply_text="",
        row=0,
        position=0,
        sort_order=0,
    )
    db_session.add(button)
    await db_session.commit()

    handler = CallbackHandler(
        BroadcastRepository(db_session),
        EmployeeRepository(db_session),
        session=db_session,
    )
    result = await handler.process(
        employee.id,
        broadcast.id,
        button.id,
        button.payload,
        actor_name=employee.full_name,
        user_max_id=employee.max_user_id,
    )
    assert result["status"] == "handled"

    clicks = [a for a in fake_logger.actions() if a["action"] == "click"]
    assert len(clicks) == 1
    assert clicks[0]["entity_type"] == "broadcast_button"
    assert clicks[0]["actor_name"] == employee.full_name
