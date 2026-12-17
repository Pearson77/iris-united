from datetime import datetime

import pytest
from sqlalchemy import BigInteger, select

from src.db.models import Broadcast, BroadcastLog, Employee
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.broadcast_service import BroadcastService, send_broadcast
from tests.conftest import FakeUsersClient, make_broadcast_service


class DummyClient:
    def __init__(self) -> None:
        self.edit_calls: list[dict[str, object]] = []
        self.delete_calls: list[str] = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        return {"body": {"mid": f"mid-{target['user_id']}"}}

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


class TestBroadcastService:
    def test_broadcast_log_target_id_uses_bigint(self):
        assert isinstance(BroadcastLog.__table__.c.target_id.type, BigInteger)

    @pytest.mark.asyncio
    async def test_broadcast_not_found(self, db_session):
        result = await send_broadcast(db_session, 999, None, None)
        assert "error" in result

    @pytest.mark.asyncio
    async def test_list_cursor_avoids_offset_and_exact_count(self, db_session):
        db_session.add_all(
            [
                Broadcast(title=str(index), content="body", created_by="admin")
                for index in range(3)
            ]
        )
        await db_session.commit()
        service = make_broadcast_service(db_session, DummyClient())

        first = await service.list(limit=2)
        cursor = first["next_cursor"]
        second = await service.list(
            limit=2,
            offset=999,
            cursor_created_at=datetime.fromisoformat(cursor["created_at"]),
            cursor_id=cursor["id"],
        )

        assert first["total"] == 3
        assert second["total"] is None
        assert len(first["items"]) == 2
        assert [item["title"] for item in second["items"]] == ["0"]

    @pytest.mark.asyncio
    async def test_logs_return_only_delivery_rows(self, db_session):
        broadcast = Broadcast(title="Test", content="Hello", created_by="admin")
        db_session.add(broadcast)
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=None,
            target_type="user",
            target_id=1,
            status="sending",
            error="",
        )
        await repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=None,
            target_type="user",
            target_id=1,
            status="clicked",
            error="",
        )
        await repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=None,
            target_type="user",
            target_id=1,
            status="sent",
            error="",
        )
        await db_session.commit()

        service = BroadcastService(repo, EmployeeRepository(db_session), DummyClient())
        logs = await service.logs(broadcast.id)

        assert [item["status"] for item in logs] == ["sent"]

    @pytest.mark.asyncio
    async def test_logs_return_only_telegram_detail_from_legacy_http_error(
        self, db_session
    ):
        broadcast = Broadcast(title="Test", content="Hello", created_by="admin")
        db_session.add(broadcast)
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=None,
            target_type="user",
            target_id=1,
            status="failed",
            error=(
                'bot-service /internal/telegram/messages returned 502: '
                '{"detail":"Telegram server says - Forbidden: user is deactivated"}'
            ),
        )
        await db_session.commit()

        service = BroadcastService(repo, EmployeeRepository(db_session), DummyClient())

        assert (await service.logs(broadcast.id))[0]["error"] == (
            "Telegram server says - Forbidden: user is deactivated"
        )

    @pytest.mark.asyncio
    async def test_partial_failed_broadcast_is_already_sent(self, db_session):
        broadcast = Broadcast(
            title="Test",
            content="Hello",
            status="partial_failed",
            created_by="admin",
        )
        db_session.add(broadcast)
        await db_session.commit()
        service = make_broadcast_service(db_session, DummyClient())

        with pytest.raises(
            ValueError, match="Редактировать можно только неотправленную"
        ):
            await service.update(broadcast_id=broadcast.id, content="Too late")
        with pytest.raises(ValueError, match="Тестовая отправка недоступна"):
            await service.test_send(broadcast.id, 42)
        assert await service.send(db_session, broadcast.id) == {
            "error": "Рассылка уже отправлена"
        }

    @pytest.mark.asyncio
    async def test_send_stores_max_message_id(self, db_session):
        messenger_user_id = 5_424_733_788
        employee = Employee(
            max_user_id=messenger_user_id,
            full_name="Test User",
            surname="Test",
            first_name="User",
            patronymic="",
        )
        broadcast = Broadcast(title="Test", content="Hello", created_by="admin")
        db_session.add_all([employee, broadcast])
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_target(broadcast.id, "person", employee.id)
        await db_session.commit()

        service = make_broadcast_service(db_session, DummyClient())
        result = await service.send(db_session, broadcast.id)

        assert result["sent"] == 1
        logs = list((await db_session.scalars(select(BroadcastLog))).all())
        assert len(logs) == 1
        assert logs[0].max_message_id == f"mid-{messenger_user_id}"
        assert logs[0].recipient_max_user_id == messenger_user_id
        assert logs[0].target_id == messenger_user_id

    @pytest.mark.asyncio
    async def test_edit_sent_message_updates_only_sent_recipients_with_saved_message_id(
        self, db_session
    ):
        employee = Employee(
            max_user_id=42,
            full_name="Test User",
            surname="Test",
            first_name="User",
            patronymic="",
        )
        broadcast = Broadcast(
            title="Test", content="Hello {full_name}", status="sent", created_by="admin"
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=employee.id,
            target_type="user",
            target_id=employee.max_user_id,
            status="sent",
            max_message_id="mid-42",
        )
        await db_session.commit()

        client = DummyClient()
        service = BroadcastService(repo, EmployeeRepository(db_session), client)
        result = await service.edit_sent_message(
            broadcast_id=broadcast.id,
            content="Updated {full_name}",
            buttons=[],
        )

        assert result == {"updated": 1, "failed": 0}
        assert client.edit_calls[0]["message_id"] == "mid-42"
        assert client.edit_calls[0]["text"] == "Updated Test User"

    @pytest.mark.asyncio
    async def test_revoke_sent_message_revokes_only_active_sent_messages(
        self, db_session
    ):
        employee = Employee(
            max_user_id=42,
            full_name="Test User",
            surname="Test",
            first_name="User",
            patronymic="",
        )
        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_log(
            broadcast_id=broadcast.id,
            employee_id=employee.id,
            target_type="user",
            target_id=employee.max_user_id,
            status="sent",
            max_message_id="mid-42",
        )
        await db_session.commit()

        client = DummyClient()
        service = BroadcastService(repo, EmployeeRepository(db_session), client)
        result = await service.revoke_sent_messages(broadcast_id=broadcast.id)

        assert result == {"revoked": 1, "failed": 0}
        assert client.delete_calls == ["mid-42"]
        refreshed = await repo.get_by_id(broadcast.id)
        assert refreshed is not None
        assert refreshed.status == "revoked"

        with pytest.raises(
            ValueError, match="Редактировать можно только неотправленную"
        ):
            await service.update(broadcast_id=broadcast.id, content="Too late")
        with pytest.raises(ValueError, match="Редактировать сообщение можно только"):
            await service.edit_sent_message(
                broadcast_id=broadcast.id, content="Too late"
            )
        with pytest.raises(ValueError, match="Тестовая отправка недоступна"):
            await service.test_send(broadcast.id, 42)
        with pytest.raises(ValueError, match="Отозвать можно только отправленную"):
            await service.revoke_sent_messages(broadcast_id=broadcast.id)
        assert await service.send(db_session, broadcast.id) == {
            "error": "Рассылка отозвана"
        }

        assert await service.delete(broadcast.id) == {
            "status": "deleted",
            "id": broadcast.id,
        }
        assert await repo.get_by_id(broadcast.id) is None

    @pytest.mark.asyncio
    async def test_revoke_becomes_terminal_only_after_all_active_messages_are_removed(
        self, db_session
    ):
        class RetryableDeleteClient(DummyClient):
            def __init__(self) -> None:
                super().__init__()
                self.fail_message_ids = {"mid-2"}

            async def delete_message(self, message_id):
                if str(message_id) in self.fail_message_ids:
                    raise RuntimeError("temporary delete failure")
                return await super().delete_message(message_id)

        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        repo = BroadcastRepository(db_session)
        for recipient_id in (1, 2):
            await repo.add_log(
                broadcast_id=broadcast.id,
                employee_id=None,
                recipient_max_user_id=recipient_id,
                target_type="user",
                target_id=recipient_id,
                status="sent",
                max_message_id=f"mid-{recipient_id}",
            )
        await db_session.commit()

        client = RetryableDeleteClient()
        service = BroadcastService(repo, EmployeeRepository(db_session), client)

        assert await service.revoke_sent_messages(broadcast_id=broadcast.id) == {
            "revoked": 1,
            "failed": 1,
        }
        partially_revoked = await repo.get_by_id(broadcast.id)
        assert partially_revoked is not None
        assert partially_revoked.status == "sent"

        client.fail_message_ids.clear()
        assert await service.revoke_sent_messages(broadcast_id=broadcast.id) == {
            "revoked": 1,
            "failed": 0,
        }
        fully_revoked = await repo.get_by_id(broadcast.id)
        assert fully_revoked is not None
        assert fully_revoked.status == "revoked"
        assert client.delete_calls == ["mid-1", "mid-2"]

    @pytest.mark.asyncio
    async def test_duplicate_clones_settings_as_draft(self, db_session):
        employee = Employee(
            max_user_id=42,
            full_name="Test User",
            surname="Test",
            first_name="User",
            patronymic="",
        )
        broadcast = Broadcast(
            title="Original",
            content="Hello {full_name}",
            status="sent",
            created_by="admin",
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_target(broadcast.id, "person", employee.id)
        await repo.set_buttons(
            broadcast.id,
            [{"text": "Confirm", "reply_text": "Thanks"}],
        )
        await db_session.commit()

        service = make_broadcast_service(db_session, DummyClient())
        result = await service.duplicate(broadcast.id, created_by="admin2")

        assert result["status"] == "draft"
        assert result["id"] != broadcast.id

        copy = await repo.get_by_id(result["id"])
        assert copy.title == "Original (копия)"
        assert copy.content == "Hello {full_name}"
        assert copy.status == "draft"
        assert copy.scheduled_at is None
        assert copy.created_by == "admin2"
        assert [(t.target_type, t.target_id) for t in copy.targets] == [
            ("person", employee.id)
        ]
        assert [(b.text, b.reply_text) for b in copy.buttons] == [("Confirm", "Thanks")]

        plans = await repo.list_delivery_plans(copy.id)
        assert [p.recipient_profile_id for p in plans] == [employee.id]

    @pytest.mark.asyncio
    async def test_duplicate_resolves_audience_under_an_author(self, db_session):
        """Копия должна иметь автора: без него users-service не отдаёт получателей."""
        employee = Employee(
            max_user_id=42,
            full_name="Test User",
            surname="Test",
            first_name="User",
            patronymic="",
        )
        broadcast = Broadcast(
            title="Original",
            content="Hello",
            status="sent",
            created_by="admin",
            created_by_id=7,
            author_subdivision_id=3,
            author_subdivision_name="Кафедра",
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await repo.add_target(broadcast.id, "person", employee.id)
        await db_session.commit()

        users_client = FakeUsersClient(db_session)
        actor_ids: list[int | None] = []
        original_resolve = users_client.resolve_audience

        async def recording_resolve(items, actor_id=None):
            actor_ids.append(actor_id)
            return await original_resolve(items, actor_id=actor_id)

        users_client.resolve_audience = recording_resolve
        service = make_broadcast_service(
            db_session, DummyClient(), users_client=users_client
        )

        # Планировщик повторов дублирует без актора — автор берётся у оригинала.
        inherited = await service.duplicate(broadcast.id, created_by="scheduler")
        inherited_copy = await repo.get_by_id(inherited["id"])
        assert inherited_copy.created_by_id == 7
        assert inherited_copy.author_subdivision_id == 3
        assert inherited_copy.author_subdivision_name == "Кафедра"
        assert actor_ids[-1] == 7

        # Человек дублирует сам — автором копии становится он.
        manual = await service.duplicate(
            broadcast.id,
            created_by="admin2",
            created_by_id=11,
            author_subdivision_id=5,
            author_subdivision_name="Другая кафедра",
            author_subdivision_ids=[5],
        )
        manual_copy = await repo.get_by_id(manual["id"])
        assert manual_copy.created_by_id == 11
        assert manual_copy.author_subdivision_id == 5
        assert actor_ids[-1] == 11
        assert [link.subdivision_id for link in manual_copy.subdivision_links] == [5]
        plans = await repo.list_delivery_plans(manual_copy.id)
        assert [p.recipient_profile_id for p in plans] == [employee.id]

    @pytest.mark.asyncio
    async def test_duplicate_missing_broadcast_returns_error(self, db_session):
        BroadcastRepository(db_session)
        service = make_broadcast_service(db_session, DummyClient())
        result = await service.duplicate(999, created_by="admin")
        assert "error" in result

    @pytest.mark.asyncio
    async def test_test_send_delivers_rendered_message_without_side_effects(
        self, db_session
    ):
        employee = Employee(
            max_user_id=42,
            full_name="Test User",
            surname="Test",
            first_name="User",
            patronymic="",
        )
        broadcast = Broadcast(
            title="Test", content="Привет!", status="draft", created_by="admin"
        )
        db_session.add_all([employee, broadcast])
        await db_session.flush()

        repo = BroadcastRepository(db_session)
        await db_session.commit()

        class RecordingClient(DummyClient):
            def __init__(self) -> None:
                super().__init__()
                self.send_calls: list[dict[str, object]] = []

            async def send_message(self, target, text, attachments=None, keyboard=None):
                self.send_calls.append({"target": target, "text": text})
                return await super().send_message(target, text, attachments, keyboard)

        client = RecordingClient()
        service = make_broadcast_service(db_session, client)

        result = await service.test_send(broadcast.id, 42)

        assert result["status"] == "sent"
        assert result["max_user_id"] == 42
        assert result["max_message_id"] == "mid-42"
        assert client.send_calls == [{"target": {"user_id": 42}, "text": "Привет!"}]

        logs = list((await db_session.scalars(select(BroadcastLog))).all())
        assert logs == []
        refreshed = await repo.get_by_id(broadcast.id)
        assert refreshed.status == "draft"

    @pytest.mark.asyncio
    async def test_test_send_zero_max_user_id_raises(self, db_session):
        broadcast = Broadcast(
            title="Test", content="Hello", status="draft", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        await db_session.commit()

        service = make_broadcast_service(db_session, DummyClient())
        with pytest.raises(ValueError):
            await service.test_send(broadcast.id, 0)

    @pytest.mark.asyncio
    async def test_test_send_rejected_for_sent_broadcast(self, db_session):
        broadcast = Broadcast(
            title="Test", content="Hello", status="sent", created_by="admin"
        )
        db_session.add(broadcast)
        await db_session.flush()
        await db_session.commit()

        service = make_broadcast_service(db_session, DummyClient())
        with pytest.raises(ValueError):
            await service.test_send(broadcast.id, 42)
