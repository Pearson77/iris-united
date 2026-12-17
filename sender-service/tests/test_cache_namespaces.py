from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient
from sqlalchemy import delete

from src.db.models import ActionLog, Broadcast, BroadcastButton, BroadcastTarget, Employee
from src.main import app
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from tests.conftest import FakeFilesClient, make_broadcast_service
from src.services.callback_handler import CallbackHandler


async def clear_state() -> None:
    async with app.state.storage.database.session() as db:
        await db.execute(delete(ActionLog))
        await db.execute(delete(BroadcastButton))
        # TestClient's SQLite database does not enforce PostgreSQL's cascading
        # foreign keys. Clear target rows explicitly before broadcast IDs reuse.
        await db.execute(delete(BroadcastTarget))
        await db.execute(delete(Broadcast))
        await db.execute(delete(Employee))
        await db.commit()


class DummyClient:
    async def send_message(self, *args, **kwargs):
        return None


def test_broadcast_writes_invalidate_broadcast_namespaces(monkeypatch):
    calls: list[tuple[str, ...]] = []

    async def fake_invalidate(*namespaces: str) -> None:
        calls.append(namespaces)

    monkeypatch.setattr(
        "src.services.broadcast_service.invalidate_cache_namespaces", fake_invalidate
    )

    with TestClient(app):
        asyncio.run(clear_state())

        async def run() -> None:
            async with app.state.storage.database.session() as db:
                service = make_broadcast_service(
                    db, DummyClient(), files_client=FakeFilesClient()
                )
                created = await service.create(
                    title="Hello",
                    content="World",
                    scheduled_at=None,
                    target_type="all_employees",
                    target_ids=[],
                    buttons=[],
                    created_by="admin",
                )
                assert created["status"] == "draft"
                assert calls[0] == ("broadcasts", "logs", "action_logs")

                calls.clear()
                updated = await service.update(
                    broadcast_id=created["id"],
                    title="Updated",
                    content="World 2",
                )
                assert updated["id"] == created["id"]
                assert calls[0] == ("broadcasts", "logs", "action_logs")

                calls.clear()
                deleted = await service.delete(created["id"])
                assert deleted["status"] == "deleted"
                assert calls[0] == ("broadcasts", "logs", "action_logs")

        asyncio.run(run())


def test_button_click_invalidate_logs_namespace(monkeypatch):
    calls: list[tuple[str, ...]] = []

    async def fake_invalidate(*namespaces: str) -> None:
        calls.append(namespaces)

    monkeypatch.setattr(
        "src.services.callback_handler.invalidate_cache_namespaces", fake_invalidate
    )

    with TestClient(app):
        asyncio.run(clear_state())

        async def run() -> None:
            async with app.state.storage.database.session() as db:
                employee = Employee(
                    max_user_id=999001,
                    full_name="Test User",
                    surname="Test",
                    first_name="User",
                    patronymic="",
                )
                broadcast = Broadcast(
                    title="Test", content="Hello", status="draft", created_by="admin"
                )
                db.add_all([employee, broadcast])
                await db.flush()
                button = BroadcastButton(
                    broadcast_id=broadcast.id,
                    text="Click",
                    payload="payload:test:999001",
                    notification="",
                    reply_text="",
                    row=0,
                    position=0,
                    sort_order=0,
                )
                db.add(button)
                await db.commit()

                handler = CallbackHandler(
                    BroadcastRepository(db), EmployeeRepository(db), session=db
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
                assert calls[0] == ("logs", "action_logs")

        asyncio.run(run())
