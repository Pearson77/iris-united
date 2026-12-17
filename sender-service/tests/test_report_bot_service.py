import pytest

from src.db.models import Broadcast
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.broadcast_service import BroadcastService
from src.services.report_bot_service import ReportBotService, parse_report_broadcast_id


class FakeSettings:
    def __init__(self, admin_ids):
        self.admin_ids = admin_ids


class FakeMaxClient:
    def __init__(self):
        self.messages = []
        self.answers = []
        self.uploads = []
        self.attachment_sends = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.messages.append({"target": target, "text": text, "keyboard": keyboard})
        return [{"message": {"body": {"mid": "m1"}}}]

    async def answer_callback(self, callback_id, notification=None, message=None):
        self.answers.append(
            {
                "callback_id": callback_id,
                "notification": notification,
                "message": message,
            }
        )

    async def upload_media(self, upload_type, *, filename, content, content_type=None):
        self.uploads.append(
            {"type": upload_type, "filename": filename, "size": len(content)}
        )
        return {"token": "tok-1"}

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        self.attachment_sends.append(
            {"target": target, "text": text, "attachments": attachments}
        )
        return [{"message": {"body": {"mid": "m2"}}}]


def _service(db_session, admin_ids):
    client = FakeMaxClient()
    broadcast_service = BroadcastService(
        BroadcastRepository(db_session),
        EmployeeRepository(db_session),
        client,
    )
    return ReportBotService(broadcast_service, FakeSettings(admin_ids)), client


async def _make_broadcast(db_session, title="Тест", status="sent"):
    broadcast = Broadcast(
        title=title, content="Привет", status=status, created_by="admin"
    )
    db_session.add(broadcast)
    await db_session.commit()
    await db_session.refresh(broadcast)
    return broadcast


def test_parse_report_broadcast_id():
    assert parse_report_broadcast_id("report:42") == 42
    assert parse_report_broadcast_id("report:abc") is None
    assert parse_report_broadcast_id("yes") is None
    assert parse_report_broadcast_id("report:") is None


class TestReportBotService:
    @pytest.mark.asyncio
    async def test_command_from_non_admin_is_ignored(self, db_session):
        service, client = _service(db_session, admin_ids=["42"])
        result = await service.handle_command(99, {"user_id": 99})
        assert result == {"status": "ignored"}
        assert client.messages == []

    @pytest.mark.asyncio
    async def test_command_lists_recent_broadcasts_as_buttons(self, db_session):
        ids = []
        for i in range(6):
            b = await _make_broadcast(db_session, title=f"Рассылка {i}")
            ids.append(b.id)
        service, client = _service(db_session, admin_ids=["42"])

        result = await service.handle_command(42, {"user_id": 42})

        assert result == {"status": "ok", "broadcasts": 5}
        assert len(client.messages) == 1
        keyboard = client.messages[0]["keyboard"]
        buttons = keyboard[0]["payload"]["buttons"]
        assert len(buttons) == 5
        payloads = [row[0]["payload"] for row in buttons]

        assert payloads == [f"report:{bid}" for bid in reversed(ids[1:])]

    @pytest.mark.asyncio
    async def test_command_with_no_broadcasts_sends_placeholder(self, db_session):
        service, client = _service(db_session, admin_ids=["42"])
        result = await service.handle_command(42, {"user_id": 42})
        assert result == {"status": "ok", "broadcasts": 0}
        assert len(client.messages) == 1
        assert client.messages[0]["keyboard"] is None

    @pytest.mark.asyncio
    async def test_callback_from_non_admin_is_ignored(self, db_session):
        service, client = _service(db_session, admin_ids=["42"])
        result = await service.handle_callback(99, 1, callback_id="cb-1")
        assert result == {"status": "ignored"}
        assert client.answers == []
        assert client.attachment_sends == []

    @pytest.mark.asyncio
    async def test_callback_sends_report_and_removes_keyboard(self, db_session):
        broadcast = await _make_broadcast(db_session)
        service, client = _service(db_session, admin_ids=["42"])

        result = await service.handle_callback(42, broadcast.id, callback_id="cb-1")

        assert result == {"status": "ok", "broadcast_id": broadcast.id}

        assert len(client.answers) == 1
        answer_message = client.answers[0]["message"]
        assert "inline_keyboard" not in str(answer_message)

        assert len(client.uploads) == 1
        assert client.uploads[0]["type"] == "file"
        assert client.uploads[0]["filename"].endswith(".xlsx")
        assert len(client.attachment_sends) == 1
        attachments = client.attachment_sends[0]["attachments"]
        assert attachments == [{"type": "file", "payload": {"token": "tok-1"}}]
        assert client.attachment_sends[0]["target"] == {"user_id": 42}
