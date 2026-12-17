"""Зеркало рассылки в переписке получателя.

Человек видит рассылку в мессенджере вперемешку с личными сообщениями, поэтому и
лента на сайте должна показывать её от лица бота. Проверяется обычная рассылка по
аудитории — той самой, которой отправляются все рассылки сервиса.
"""

import pytest

from src.db.models import (
    DIALOG_DIRECTION_OUT,
    DIALOG_MESSAGE_BROADCAST,
    dialog_key_for_messenger,
)
from src.repositories.dialog_repository import DialogRepository
from src.services.admin_maintenance_service import AdminMaintenanceService
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry
from src.services.dialog_service import DialogService
from tests.conftest import FakeUsersClient, make_broadcast_service
from tests.test_broadcast_multichannel import RecordingClient


def _dialog_service(session, users_client, channels) -> DialogService:
    return DialogService(
        DialogRepository(session), users_client=users_client, channels=channels
    )


async def _send_to_everyone(service, content="Привет {full_name}"):
    created = await service.create(
        title="Рассылка",
        content=content,
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="Деканат",
    )
    return created["id"], await service.send(service.broadcast_repo.session, created["id"])


@pytest.mark.asyncio
async def test_broadcast_is_mirrored_into_the_recipient_dialog(db_session):
    await AdminMaintenanceService(db_session).create_employee(
        actor_name="admin", full_name="Иванов Иван", max_user_id=601, role_ids=[]
    )
    users = FakeUsersClient(db_session)
    max_client = RecordingClient("max")
    channels = ChannelRegistry.max_only(max_client)
    dialogs = _dialog_service(db_session, users, channels)
    service = make_broadcast_service(
        db_session,
        max_client,
        users_client=users,
        channels=channels,
        dialog_service=dialogs,
    )

    broadcast_id, result = await _send_to_everyone(service)

    assert result == {"sent": 1, "failed": 0, "total": 1}
    dialog = await dialogs.repo.get_by_key(dialog_key_for_messenger(CHANNEL_MAX, 601))
    assert dialog is not None
    messages = await dialogs.repo.messages(dialog.id)
    assert len(messages) == 1
    message = messages[0]
    assert message.direction == DIALOG_DIRECTION_OUT
    assert message.kind == DIALOG_MESSAGE_BROADCAST
    assert message.broadcast_id == broadcast_id
    assert message.text_body == "Привет Иванов Иван"
    assert message.author_name == "Деканат"
    # Тред заводит сама рассылка -- ответить в нём можно сразу, не дожидаясь
    # первого входящего сообщения.
    assert dialog.max_user_id == 601
    assert dialog.last_message_preview == "Привет Иванов Иван"


@pytest.mark.asyncio
async def test_mirror_lands_in_every_channel_the_recipient_was_reached_through(db_session):
    employee = await AdminMaintenanceService(db_session).create_employee(
        actor_name="admin", full_name="Оба Канала", max_user_id=602, role_ids=[]
    )
    users = FakeUsersClient(db_session)
    users.telegram_ids[employee["id"]] = 902
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    channels = ChannelRegistry.build(max_client, telegram_client)
    dialogs = _dialog_service(db_session, users, channels)
    service = make_broadcast_service(
        db_session,
        max_client,
        users_client=users,
        channels=channels,
        dialog_service=dialogs,
    )

    await _send_to_everyone(service, content="Одно на двоих")

    max_dialog = await dialogs.repo.get_by_key(dialog_key_for_messenger(CHANNEL_MAX, 602))
    telegram_dialog = await dialogs.repo.get_by_key(
        dialog_key_for_messenger(CHANNEL_TELEGRAM, 902)
    )
    assert max_dialog.id != telegram_dialog.id
    assert [m.channel for m in await dialogs.repo.messages(max_dialog.id)] == [CHANNEL_MAX]
    assert [m.channel for m in await dialogs.repo.messages(telegram_dialog.id)] == [
        CHANNEL_TELEGRAM
    ]


@pytest.mark.asyncio
async def test_failed_delivery_is_not_mirrored(db_session):
    await AdminMaintenanceService(db_session).create_employee(
        actor_name="admin", full_name="Недоступный", max_user_id=603, role_ids=[]
    )
    users = FakeUsersClient(db_session)
    max_client = RecordingClient("max", fail=True)
    channels = ChannelRegistry.max_only(max_client)
    dialogs = _dialog_service(db_session, users, channels)
    service = make_broadcast_service(
        db_session,
        max_client,
        users_client=users,
        channels=channels,
        dialog_service=dialogs,
    )

    _, result = await _send_to_everyone(service)

    assert result["failed"] == 1
    dialog = await dialogs.repo.get_by_key(dialog_key_for_messenger(CHANNEL_MAX, 603))
    assert dialog is None or await dialogs.repo.messages(dialog.id) == []
