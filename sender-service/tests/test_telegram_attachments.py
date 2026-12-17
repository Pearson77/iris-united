
import pytest

from src.services.admin_maintenance_service import AdminMaintenanceService
from src.services.channels import ChannelRegistry
from tests.conftest import FakeFilesClient, FakeUsersClient, make_broadcast_service


class MaxStub:
    def __init__(self) -> None:
        self.uploads: list[str] = []

    async def upload_media(self, upload_type, *, filename, content, content_type=None):
        self.uploads.append(upload_type)
        return {"token": "max-token"}

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        return {"body": {"mid": f"max-{target['user_id']}"}}


class TelegramStub:
    def __init__(self) -> None:
        self.uploads: list[dict] = []
        self.by_id: list[dict] = []

    async def send_with_file(
        self,
        target,
        text,
        *,
        attachment_type,
        filename,
        content,
        content_type=None,
        keyboard=None,
    ):
        self.uploads.append(
            {
                "target": target,
                "attachment_type": attachment_type,
                "filename": filename,
                "content": content,
            }
        )
        return {
            "responses": [{"message_id": f"tg-{target['user_id']}"}],
            "file_id": "cached-file-id",
        }

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        self.by_id.append({"target": target, "attachments": attachments})
        return {"message_id": f"tg-{target['user_id']}"}

    async def edit_message(
        self, message_id, text, attachments=None, keyboard=None, **kwargs
    ):
        return {"ok": True}

    async def delete_message(self, message_id, **kwargs):
        return {"ok": True}


async def _service_with_attachment(db_session, *, recipients):
    users = FakeUsersClient(db_session)
    for profile_id, name, max_id, tg_id in recipients:
        if max_id is not None:
            employee = await AdminMaintenanceService(db_session).create_employee(
                actor_name="admin", full_name=name, max_user_id=max_id, role_ids=[]
            )
            if tg_id is not None:
                users.telegram_ids[employee["id"]] = tg_id
        else:
            users.add_recipient(profile_id, name, telegram_user_id=tg_id)

    max_client, telegram_client, files = MaxStub(), TelegramStub(), FakeFilesClient()
    service = make_broadcast_service(
        db_session,
        max_client,
        users_client=users,
        files_client=files,
        channels=ChannelRegistry.build(max_client, telegram_client),
    )
    created = await service.create(
        title="С вложением",
        content="Привет",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="admin",
        attachment_type="image",
        attachment_filename="pic.png",
        attachment_content=b"file-bytes",
        attachment_content_type="image/png",
    )
    return service, created["id"], max_client, telegram_client, files


@pytest.mark.asyncio
async def test_first_delivery_uploads_and_the_rest_reuse_the_file_id(db_session):

    service, broadcast_id, _max, telegram, _files = await _service_with_attachment(
        db_session,
        recipients=[(9101, "Аня", None, 801), (9102, "Боря", None, 802)],
    )

    await service.send(db_session, broadcast_id)

    assert len(telegram.uploads) == 1
    assert telegram.uploads[0]["target"] == {"user_id": 801}
    assert telegram.uploads[0]["content"] == b"file-bytes"

    assert len(telegram.by_id) == 1
    assert telegram.by_id[0]["target"] == {"user_id": 802}
    assert telegram.by_id[0]["attachments"] == [
        {"type": "image", "payload": {"file_id": "cached-file-id"}}
    ]

    broadcast = await service.broadcast_repo.get_by_id(broadcast_id)
    assert broadcast.telegram_file_id == "cached-file-id"


@pytest.mark.asyncio
async def test_a_cached_file_id_skips_the_upload_entirely(db_session):
    service, broadcast_id, _max, telegram, files = await _service_with_attachment(
        db_session, recipients=[(9103, "Единственный", None, 803)]
    )
    broadcast = await service.broadcast_repo.get_by_id(broadcast_id)
    broadcast.telegram_file_id = "already-cached"
    await service.broadcast_repo.session.commit()

    await service.send(db_session, broadcast_id)

    assert telegram.uploads == []
    assert telegram.by_id[0]["attachments"] == [
        {"type": "image", "payload": {"file_id": "already-cached"}}
    ]

    assert files.downloads == []


@pytest.mark.asyncio
async def test_max_keeps_its_own_token_flow(db_session):
    (
        service,
        broadcast_id,
        max_client,
        telegram,
        _files,
    ) = await _service_with_attachment(db_session, recipients=[(9104, "Оба", 504, 804)])

    await service.send(db_session, broadcast_id)

    assert max_client.uploads == ["image"]
    assert len(telegram.uploads) == 1


@pytest.mark.asyncio
async def test_clearing_the_attachment_drops_the_cached_file_id(db_session):
    service, broadcast_id, _max, _tg, _files = await _service_with_attachment(
        db_session, recipients=[(9105, "Кто-то", None, 805)]
    )
    broadcast = await service.broadcast_repo.get_by_id(broadcast_id)
    broadcast.telegram_file_id = "stale-id"
    await service.broadcast_repo.session.commit()

    await service.broadcast_repo.clear_attachment(broadcast)
    await service.broadcast_repo.session.commit()

    refreshed = await service.broadcast_repo.get_by_id(broadcast_id)
    assert refreshed.telegram_file_id is None


@pytest.mark.asyncio
async def test_replacing_the_attachment_drops_the_cached_file_id(db_session):
    service, broadcast_id, _max, _tg, _files = await _service_with_attachment(
        db_session, recipients=[(9106, "Кто-то", None, 806)]
    )
    broadcast = await service.broadcast_repo.get_by_id(broadcast_id)
    broadcast.telegram_file_id = "stale-id"
    await service.broadcast_repo.session.commit()

    await service.update(
        broadcast_id=broadcast_id,
        attachment_type="image",
        attachment_filename="new.png",
        attachment_content=b"new-bytes",
        attachment_content_type="image/png",
    )

    refreshed = await service.broadcast_repo.get_by_id(broadcast_id)
    assert refreshed.telegram_file_id is None
