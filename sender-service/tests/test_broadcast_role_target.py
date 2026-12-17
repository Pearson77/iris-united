import pytest

from src.db.models import Broadcast, BroadcastTarget, Employee, employee_roles
from src.repositories.role_repository import RoleRepository
from tests.conftest import make_broadcast_service


class DummyClient:
    def __init__(self) -> None:
        self.sent_to: list[int] = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.sent_to.append(target["user_id"])
        return {"body": {"mid": f"mid-{target['user_id']}"}}

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        return await self.send_message(target, text, attachments, keyboard)


class TestBroadcastRoleTarget:

    @pytest.mark.asyncio
    async def _add_role_membership(
        self, db_session, employee_id: int, role_id: int
    ) -> None:
        await db_session.execute(
            employee_roles.insert().values(employee_id=employee_id, role_id=role_id)
        )

    @pytest.mark.asyncio
    async def test_send_to_role_target(self, db_session):
        role_repo = RoleRepository(db_session)
        role = await role_repo.create(name="Студент")

        emp_with_role = Employee(
            max_user_id=4001,
            full_name="Student User",
            surname="Student",
            first_name="User",
            patronymic="",
        )
        db_session.add(emp_with_role)
        await db_session.flush()

        emp_without_role = Employee(
            max_user_id=4002,
            full_name="Other User",
            surname="Other",
            first_name="User",
            patronymic="",
        )
        db_session.add(emp_without_role)
        await db_session.flush()

        await self._add_role_membership(db_session, emp_with_role.id, role.id)
        await db_session.flush()

        broadcast = Broadcast(
            title="Role Test", content="Hello {full_name}", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="role", target_id=role.id
        )
        db_session.add(target)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 1
        assert emp_with_role.max_user_id in client.sent_to
        assert emp_without_role.max_user_id not in client.sent_to

    @pytest.mark.asyncio
    async def test_send_to_role_with_rendered_text(self, db_session):
        role_repo = RoleRepository(db_session)
        role = await role_repo.create(name="Преподаватель")

        emp = Employee(
            max_user_id=5001,
            full_name="Teacher User",
            surname="Teacher",
            first_name="User",
            patronymic="",
        )
        db_session.add(emp)
        await db_session.flush()
        await self._add_role_membership(db_session, emp.id, role.id)
        await db_session.flush()

        broadcast = Broadcast(
            title="Role Test", content="Привет, {full_name}!", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="role", target_id=role.id
        )
        db_session.add(target)
        await db_session.commit()

        messages: list[str] = []

        class RecordingClient:
            async def send_message(self, target, text, attachments=None, keyboard=None):
                messages.append(text)
                return {"body": {"mid": f"mid-{target['user_id']}"}}

            async def send_with_attachment_retry(
                self, target, text, attachments=None, keyboard=None
            ):
                return await self.send_message(target, text, attachments, keyboard)

        client = RecordingClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 1
        assert len(messages) == 1
        assert "Привет, Teacher User!" in messages[0]

    @pytest.mark.asyncio
    async def test_multiple_employees_same_role(self, db_session):
        role_repo = RoleRepository(db_session)
        role = await role_repo.create(name="Группа")

        emp_ids = [6001, 6002, 6003]
        employees = []
        for uid in emp_ids:
            emp = Employee(max_user_id=uid, full_name=f"User {uid}")
            db_session.add(emp)
            await db_session.flush()
            await self._add_role_membership(db_session, emp.id, role.id)
            employees.append(emp)
        await db_session.commit()

        broadcast = Broadcast(title="Group Test", content="Message", created_by="admin")
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="role", target_id=role.id
        )
        db_session.add(target)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 3
        assert sorted(client.sent_to) == sorted(emp_ids)

    @pytest.mark.asyncio
    async def test_role_target_no_employees(self, db_session):
        role_repo = RoleRepository(db_session)
        role = await role_repo.create(name="EmptyRole")

        broadcast = Broadcast(title="Empty Role", content="Nobody", created_by="admin")
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="role", target_id=role.id
        )
        db_session.add(target)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 0
        assert result["total"] == 0

    @pytest.mark.asyncio
    async def test_full_pipeline_create_then_send_by_role(self, db_session):
        role_repo = RoleRepository(db_session)
        role = await role_repo.create(name="Ответственный")
        other_role = await role_repo.create(name="Чаты")

        expected_uids = []
        for uid in (7001, 7002):
            emp = Employee(max_user_id=uid, full_name=f"Resp {uid}")
            db_session.add(emp)
            await db_session.flush()
            await self._add_role_membership(db_session, emp.id, role.id)
            expected_uids.append(uid)
        outsider = Employee(max_user_id=7003, full_name="Chat Only")
        db_session.add(outsider)
        await db_session.flush()
        await self._add_role_membership(db_session, outsider.id, other_role.id)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        created = await service.create(
            title="Role pipeline",
            content="Привет, {full_name}!",
            scheduled_at=None,
            target_type="role",
            target_ids=[role.id],
            buttons=[],
            created_by="admin",
        )

        plan = await service.delivery_plan(created["id"])
        assert plan["summary"]["total"] == 2
        assert plan["summary"]["employee_total"] == 2

        result = await service.send(db_session, created["id"])
        assert result["sent"] == 2
        assert result["failed"] == 0
        assert sorted(client.sent_to) == expected_uids

    @pytest.mark.asyncio
    async def test_create_role_target_without_ids_is_rejected(self, db_session):
        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        with pytest.raises(ValueError, match="получателя"):
            await service.create(
                title="No roles picked",
                content="Hello",
                scheduled_at=None,
                target_type="role",
                target_ids=[],
                buttons=[],
                created_by="admin",
            )

    @pytest.mark.asyncio
    async def test_update_target_type_without_ids_does_not_crash(self, db_session):
        role_repo = RoleRepository(db_session)
        role = await role_repo.create(name="Роль")
        emp = Employee(max_user_id=8001, full_name="Emp")
        db_session.add(emp)
        await db_session.flush()
        await self._add_role_membership(db_session, emp.id, role.id)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        created = await service.create(
            title="To edit",
            content="Hello",
            scheduled_at=None,
            target_type="role",
            target_ids=[role.id],
            buttons=[],
            created_by="admin",
        )
        with pytest.raises(ValueError, match="получателя"):
            await service.update(broadcast_id=created["id"], target_type="role")

    @pytest.mark.asyncio
    async def test_role_target_not_found(self, db_session):
        broadcast = Broadcast(title="Bad Role", content="Nowhere", created_by="admin")
        db_session.add(broadcast)
        await db_session.flush()

        target = BroadcastTarget(
            broadcast_id=broadcast.id, target_type="role", target_id=99999
        )
        db_session.add(target)
        await db_session.commit()

        client = DummyClient()
        service = make_broadcast_service(db_session, client)
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 0
        assert result["failed"] == 0
