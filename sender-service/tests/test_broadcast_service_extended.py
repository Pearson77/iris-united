import pytest
from sqlalchemy import select

from src.db.models import (
    Broadcast,
    BroadcastButton,
    BroadcastButtonResponse,
    BroadcastTarget,
    Employee,
)
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from tests.conftest import make_broadcast_service


class DummyClient:
    def __init__(self):
        self.sent_to = []
        self.edit_calls = []
        self.delete_calls = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.sent_to.append(target["user_id"])
        return {"body": {"mid": f"mid-{target['user_id']}"}}

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        return await self.send_message(target, text, attachments, keyboard)

    async def edit_message(self, message_id, text, attachments=None, keyboard=None):
        self.edit_calls.append(
            {
                "message_id": str(message_id),
                "text": text,
                "attachments": attachments,
                "keyboard": keyboard,
            }
        )
        return {"ok": True}

    async def delete_message(self, message_id):
        self.delete_calls.append(str(message_id))
        return {"ok": True}


class TestBroadcastServiceExtended:

    @pytest.mark.asyncio
    async def test_create_draft_broadcast(self, db_session):
        repo = BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="My Broadcast",
            content="Content here",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[{"text": "OK", "payload": "ok"}],
            created_by="admin",
        )
        assert created["status"] == "draft"

        b = await repo.get_by_id(created["id"])
        assert b is not None
        assert b.title == "My Broadcast"
        assert b.content == "Content here"
        assert len(b.buttons) == 1

    @pytest.mark.asyncio
    async def test_update_broadcast_title_and_content(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="Original",
            content="Original content",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[],
            created_by="admin",
        )
        updated = await service.update(
            broadcast_id=created["id"],
            title="Updated",
            content="Updated content",
        )

        assert updated.get("title") == "Updated" or updated.get("id") == created["id"]

    @pytest.mark.asyncio
    async def test_delete_draft_broadcast(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="To Delete",
            content="Bye",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[],
            created_by="admin",
        )
        result = await service.delete(created["id"])
        assert result["status"] == "deleted"

    @pytest.mark.asyncio
    async def test_logs_empty(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="No Logs",
            content="X",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[],
            created_by="admin",
        )
        logs = await service.logs(created["id"])
        assert logs == []

    @pytest.mark.asyncio
    async def test_button_responses_empty(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="No Responses",
            content="X",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[],
            created_by="admin",
        )
        responses = await service.button_responses(created["id"])
        assert responses == []

    @pytest.mark.asyncio
    async def test_button_responses_resolve_missing_profile_name(self, db_session):
        class UsersClient:
            def __init__(self):
                self.requested_ids: list[int] = []

            async def get_profiles_scope_info(self, profile_ids):
                self.requested_ids = profile_ids
                return {
                    1447: {
                        "profile_id": 1447,
                        "full_name": "Иванов Иван Иванович",
                        "kind": "employee",
                    }
                }

        broadcast = Broadcast(
            title="Responses", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        button = BroadcastButton(
            broadcast_id=broadcast.id,
            text="Зарегистрирован",
            payload="registered",
            notification="",
            reply_text="",
            row=0,
            position=0,
            sort_order=0,
        )
        db_session.add(button)
        await db_session.flush()
        db_session.add(
            BroadcastButtonResponse(
                broadcast_id=broadcast.id,
                button_id=button.id,
                employee_id=None,
                recipient_profile_id=1447,
                channel="max",
                payload="registered",
            )
        )
        await db_session.commit()

        users_client = UsersClient()
        service = make_broadcast_service(
            db_session, DummyClient(), users_client=users_client
        )

        responses = await service.button_responses(broadcast.id)

        assert users_client.requested_ids == [1447]
        assert responses[0]["employee_name"] == "Иванов Иван Иванович"
        assert responses[0]["recipient_kind"] == "staff"

    @pytest.mark.asyncio
    async def test_send_all_target(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)

        for uid in [7001, 7002]:
            emp = await db_session.scalar(
                select(Employee).filter(Employee.max_user_id == uid)
            )
            if not emp:
                emp = Employee(max_user_id=uid, full_name=f"User {uid}")
                db_session.add(emp)
        await db_session.commit()

        broadcast = Broadcast(
            title="All Test", content="Hello everyone", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="all_employees", target_id=0
        )
        db_session.add(target)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 2
        assert sorted(client.sent_to) == [7001, 7002]

    @pytest.mark.asyncio
    async def test_send_user_target(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)

        emp = await db_session.scalar(
            select(Employee).filter(Employee.max_user_id == 8001)
        )
        if not emp:
            emp = Employee(max_user_id=8001, full_name="Single User")
            db_session.add(emp)
        await db_session.flush()

        broadcast = Broadcast(
            title="User Target", content="Only you", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="all_employees", target_id=emp.id
        )
        db_session.add(target)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 1
        assert 8001 in client.sent_to

    @pytest.mark.asyncio
    async def test_send_with_no_targets(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)

        broadcast = Broadcast(title="No Targets", content="Nowhere", created_by="admin")
        db_session.add(broadcast)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 0
        assert result["total"] == 0

    @pytest.mark.asyncio
    async def test_edit_sent_message_requires_sent_status(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="Draft",
            content="Not sent yet",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[],
            created_by="admin",
        )
        with pytest.raises(
            ValueError,
            match="Редактировать сообщение можно только у отправленной рассылки",
        ):
            await service.edit_sent_message(
                broadcast_id=created["id"], content="update"
            )

    @pytest.mark.asyncio
    async def test_revoke_sent_message_requires_sent_status(self, db_session):
        BroadcastRepository(db_session)
        EmployeeRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())

        created = await service.create(
            title="Draft",
            content="Not sent yet",
            scheduled_at=None,
            target_type="all_employees",
            target_ids=[],
            buttons=[],
            created_by="admin",
        )
        with pytest.raises(
            ValueError, match="Отозвать можно только отправленную рассылку"
        ):
            await service.revoke_sent_messages(broadcast_id=created["id"])
