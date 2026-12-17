
import pytest

from src.services.admin_maintenance_service import AdminMaintenanceService
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry
from tests.conftest import FakeUsersClient, make_broadcast_service


class RecordingClient:

    def __init__(
        self, prefix: str, *, fail: bool = False, error: str | None = None
    ) -> None:
        self.prefix = prefix
        self.fail = fail
        self.error = error
        self.sent: list[dict] = []
        self.edited: list[dict] = []
        self.deleted: list[dict] = []

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        if self.fail:
            raise RuntimeError(self.error or f"{self.prefix} is down")
        self.sent.append({"target": target, "text": text, "attachments": attachments})
        return {"body": {"mid": f"{self.prefix}-{target['user_id']}"}}

    async def send_message(self, target, text, attachments=None, keyboard=None):
        return await self.send_with_attachment_retry(
            target, text, attachments, keyboard
        )

    async def edit_message(
        self, message_id, text, attachments=None, keyboard=None, **kwargs
    ):
        self.edited.append(
            {"message_id": message_id, "text": text, "chat_id": kwargs.get("chat_id")}
        )
        return {"ok": True}

    async def delete_message(self, message_id, **kwargs):
        self.deleted.append(
            {"message_id": message_id, "chat_id": kwargs.get("chat_id")}
        )
        return {"ok": True}


async def _employee(session, full_name: str, max_user_id: int | None):
    return await AdminMaintenanceService(session).create_employee(
        actor_name="admin", full_name=full_name, max_user_id=max_user_id, role_ids=[]
    )


def _service(session, users_client, *, max_client, telegram_client):
    return make_broadcast_service(
        session,
        max_client,
        users_client=users_client,
        channels=ChannelRegistry.build(max_client, telegram_client),
    )


async def _send_all(service, *, content="Привет {full_name}", buttons=None):
    created = await service.create(
        title="Рассылка",
        content=content,
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=buttons or [],
        created_by="admin",
    )
    result = await service.send(service.broadcast_repo.session, created["id"])
    return created["id"], result


@pytest.mark.asyncio
async def test_recipient_with_both_bindings_gets_both_messages(db_session):
    employee = await _employee(db_session, "Оба Канала", 501)
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 901
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, result = await _send_all(service)

    assert [c["target"] for c in max_client.sent] == [{"user_id": 501}]
    assert [c["target"] for c in telegram_client.sent] == [{"user_id": 901}]

    assert result == {"sent": 1, "failed": 0, "total": 1}
    plan = await service.delivery_plan(broadcast_id)
    assert len(plan["items"]) == 1
    assert plan["items"][0]["max_message_id"] == "max-501"
    assert plan["items"][0]["telegram_message_id"] == "tg-901"

    logs = await service.logs(broadcast_id)
    assert sorted(log["channel"] for log in logs) == [CHANNEL_MAX, CHANNEL_TELEGRAM]


@pytest.mark.asyncio
async def test_single_binding_gets_exactly_one_message(db_session):
    await _employee(db_session, "Только MAX", 502)
    users = FakeUsersClient(db_session)
    users.add_recipient(9002, "Только TG", telegram_user_id=902)
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, result = await _send_all(service)

    assert [c["target"] for c in max_client.sent] == [{"user_id": 502}]
    assert [c["target"] for c in telegram_client.sent] == [{"user_id": 902}]
    assert result == {"sent": 2, "failed": 0, "total": 2}
    assert len(await service.logs(broadcast_id)) == 2


@pytest.mark.asyncio
async def test_telegram_only_recipient_is_planned(db_session):
    users = FakeUsersClient(db_session)
    users.add_recipient(9003, "Только TG", telegram_user_id=903)
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    created = await service.create(
        title="Рассылка",
        content="Привет",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="admin",
    )
    plan = await service.delivery_plan(created["id"])
    assert len(plan["items"]) == 1
    assert plan["items"][0]["recipient_max_user_id"] is None
    assert plan["items"][0]["recipient_telegram_user_id"] == 903
    assert plan["items"][0]["recipient_address"] == "903"


@pytest.mark.asyncio
async def test_recipient_with_no_binding_is_dropped(db_session):
    users = FakeUsersClient(db_session)
    users.add_recipient(9004, "Без бота")
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    created = await service.create(
        title="Рассылка",
        content="Привет",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="admin",
    )
    assert (await service.delivery_plan(created["id"]))["items"] == []


@pytest.mark.asyncio
async def test_one_failing_channel_still_counts_the_recipient_as_reached(db_session):
    employee = await _employee(db_session, "Оба Канала", 504)
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 904
    max_client = RecordingClient("max")
    telegram_client = RecordingClient(
        "tg",
        fail=True,
        error=(
            'bot-service /internal/telegram/messages returned 403: '
            '{"detail":"Пользователь заблокировал бота"}'
        ),
    )
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, result = await _send_all(service)

    assert result == {"sent": 1, "failed": 0, "total": 1}
    broadcast = await service.get(broadcast_id)
    # The person was reached, while the broadcast still exposes a failed
    # channel so its author can inspect the delivery error.
    assert broadcast["status"] == "partial_failed"
    assert "не во все мессенджеры" in broadcast["dispatch_error"]

    plan = await service.delivery_plan(broadcast_id)
    assert plan["items"][0]["status"] == "sent"
    assert plan["items"][0]["error"] == "Пользователь заблокировал бота"

    logs = {log["channel"]: log for log in await service.logs(broadcast_id)}
    assert logs[CHANNEL_MAX]["status"] == "sent"
    assert logs[CHANNEL_TELEGRAM]["status"] == "failed"
    assert logs[CHANNEL_TELEGRAM]["error"] == "Пользователь заблокировал бота"


@pytest.mark.asyncio
async def test_all_channels_failing_marks_the_recipient_failed(db_session):
    employee = await _employee(db_session, "Оба Канала", 505)
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 905
    max_client = RecordingClient("max", fail=True)
    telegram_client = RecordingClient("tg", fail=True)
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, result = await _send_all(service)

    assert result == {"sent": 0, "failed": 1, "total": 1}
    assert (await service.get(broadcast_id))["status"] == "failed"
    assert (await service.delivery_plan(broadcast_id))["items"][0]["status"] == "failed"


@pytest.mark.asyncio
async def test_log_count_is_per_person_not_per_message(db_session):
    employee = await _employee(db_session, "Оба Канала", 506)
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 906
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, _ = await _send_all(service)

    assert len(await service.logs(broadcast_id)) == 2
    listing = await service.list()
    item = next(b for b in listing["items"] if b["id"] == broadcast_id)
    assert item["log_count"] == 1


@pytest.mark.asyncio
async def test_edit_and_revoke_route_each_message_to_its_own_channel(db_session):
    employee = await _employee(db_session, "Оба Канала", 507)
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 907
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, _ = await _send_all(service, content="Первая версия")

    await service.edit_sent_message(broadcast_id=broadcast_id, content="Вторая версия")
    assert [e["message_id"] for e in max_client.edited] == ["max-507"]
    assert [e["message_id"] for e in telegram_client.edited] == ["tg-907"]

    assert max_client.edited[0]["chat_id"] is None
    assert telegram_client.edited[0]["chat_id"] == 907

    await service.revoke_sent_messages(broadcast_id=broadcast_id)
    assert [d["message_id"] for d in max_client.deleted] == ["max-507"]
    assert telegram_client.deleted == [{"message_id": "tg-907", "chat_id": 907}]


@pytest.mark.asyncio
async def test_edit_and_revoke_skip_a_channel_that_is_no_longer_configured(db_session):
    employee = await _employee(db_session, "Оба Канала", 508)
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 908
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, _ = await _send_all(service, content="Первая версия")

    service.channels = ChannelRegistry.max_only(max_client)

    edit_result = await service.edit_sent_message(
        broadcast_id=broadcast_id, content="Вторая версия"
    )
    assert edit_result["failed"] == 1
    assert [e["message_id"] for e in max_client.edited] == ["max-508"]
    assert telegram_client.edited == []

    revoke_result = await service.revoke_sent_messages(broadcast_id=broadcast_id)
    assert revoke_result["failed"] == 1
    assert [d["message_id"] for d in max_client.deleted] == ["max-508"]
    assert telegram_client.deleted == []


@pytest.mark.asyncio
async def test_edit_does_not_cross_a_telegram_id_with_someone_elses_max_id(db_session):
    alice = await _employee(db_session, "Алиса", 700)
    bob = await _employee(db_session, "Борис", 800)
    users = FakeUsersClient(db_session)

    users.telegram_ids[bob["id"]] = 700
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session, users, max_client=max_client, telegram_client=telegram_client
    )

    broadcast_id, _ = await _send_all(service, content="Здравствуйте, {full_name}")

    await service.edit_sent_message(
        broadcast_id=broadcast_id, content="Новый текст для {full_name}"
    )
    telegram_edit = next(
        e for e in telegram_client.edited if e["message_id"] == "tg-700"
    )
    assert "Борис" in telegram_edit["text"]
    max_edit = next(e for e in max_client.edited if e["message_id"] == "max-700")
    assert "Алиса" in max_edit["text"]
    assert alice["id"] != bob["id"]
