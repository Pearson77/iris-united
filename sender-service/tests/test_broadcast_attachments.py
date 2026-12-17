from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from src.db.models import Employee
from src.main import app
from tests.conftest import FakeFilesClient, make_broadcast_service


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 16


class DummyClient:
    def __init__(self) -> None:
        self.upload_calls: list[dict[str, object]] = []
        self.send_calls: list[dict[str, object]] = []

    async def upload_media(
        self,
        upload_type: str,
        *,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ):
        self.upload_calls.append(
            {
                "upload_type": upload_type,
                "filename": filename,
                "content": content,
                "content_type": content_type,
            }
        )
        if upload_type == "image":
            return {"photos": {"photo-id-abc": {"token": "photo-token-123"}}}
        return {"token": "token-123"}

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        self.send_calls.append(
            {
                "target": target,
                "text": text,
                "attachments": attachments,
                "keyboard": keyboard,
            }
        )


@pytest.mark.asyncio
async def test_broadcast_attachment_serialization_and_update_keep_existing(db_session):
    client = DummyClient()
    files = FakeFilesClient()
    service = make_broadcast_service(db_session, client, files_client=files)

    created = await service.create(
        title="With attachment",
        content="Hello",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="admin",
        attachment_type="file",
        attachment_filename="picture.png",
        attachment_content=PNG_BYTES,
        attachment_content_type="image/png",
    )

    assert created["status"] == "draft"
    file_id = files.uploads and files.files[max(files.files)]["id"]
    assert files.uploads == [
        {"broadcast_id": created["id"], "filename": "picture.png", "content": PNG_BYTES}
    ]

    detail = await service.get(created["id"])
    assert detail is not None
    assert detail["attachment_type"] == "file"
    assert detail["attachment"]["delivery_type"] == "file"
    assert detail["attachment"]["file_id"] == file_id
    assert detail["attachment"]["original_filename"] == "picture.png"
    assert detail["attachment"]["mime_type"] == "image/png"

    assert (
        detail["attachment"]["url"]
        == f"/api/sender/broadcasts/{created['id']}/attachment"
    )

    items = (await service.list())["items"]
    assert items[0]["attachment"]["file_id"] == file_id

    updated = await service.update(broadcast_id=created["id"], title="Updated title")
    assert updated["status"] == "draft"

    refreshed = await service.get(created["id"])
    assert refreshed is not None
    assert refreshed["attachment"]["file_id"] == file_id
    assert files.deleted == []


@pytest.mark.asyncio
async def test_duplicating_a_broadcast_copies_the_file_server_side(db_session):
    client = DummyClient()
    files = FakeFilesClient()
    service = make_broadcast_service(db_session, client, files_client=files)

    created = await service.create(
        title="Original",
        content="Hello",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="admin",
        attachment_type="file",
        attachment_filename="picture.png",
        attachment_content=PNG_BYTES,
        attachment_content_type="image/png",
    )
    source_file_id = (await service.get(created["id"]))["attachment"]["file_id"]

    copy = await service.duplicate(created["id"], created_by="admin2")

    assert files.copied == [source_file_id]
    assert files.downloads == []
    copied_attachment = (await service.get(copy["id"]))["attachment"]
    assert copied_attachment["file_id"] != source_file_id
    assert copied_attachment["original_filename"] == "picture.png"


@pytest.mark.asyncio
async def test_broadcast_send_uploads_attachment_and_sends_max_payload(db_session):
    employee = Employee(
        max_user_id=42,
        full_name="Test User",
        surname="Test",
        first_name="User",
        patronymic="",
    )
    db_session.add(employee)
    await db_session.flush()

    client = DummyClient()
    files = FakeFilesClient()
    service = make_broadcast_service(db_session, client, files_client=files)

    created = await service.create(
        title="Send attachment",
        content="Hello",
        scheduled_at=None,
        target_type="person",
        target_ids=[employee.id],
        buttons=[],
        created_by="admin",
        attachment_type="file",
        attachment_filename="picture.png",
        attachment_content=PNG_BYTES,
        attachment_content_type="image/png",
    )

    result = await service.send(db_session, created["id"])

    assert result["total"] == 1
    assert files.downloads == [max(files.files)]
    assert client.upload_calls == [
        {
            "upload_type": "file",
            "filename": "picture.png",
            "content": PNG_BYTES,
            "content_type": "image/png",
        }
    ]
    assert client.send_calls == [
        {
            "target": {"user_id": 42},
            "text": "Hello",
            "attachments": [
                {
                    "type": "file",
                    "payload": {"token": "token-123"},
                }
            ],
            "keyboard": None,
        }
    ]


@pytest.mark.asyncio
async def test_broadcast_send_uploads_image_attachment_and_sends_max_payload(
    db_session,
):
    employee = Employee(
        max_user_id=99,
        full_name="Image User",
        surname="Image",
        first_name="User",
        patronymic="",
    )
    db_session.add(employee)
    await db_session.flush()

    client = DummyClient()
    files = FakeFilesClient()
    service = make_broadcast_service(db_session, client, files_client=files)

    created = await service.create(
        title="Send image",
        content="Hello",
        scheduled_at=None,
        target_type="person",
        target_ids=[employee.id],
        buttons=[],
        created_by="admin",
        attachment_type="image",
        attachment_filename="picture.png",
        attachment_content=PNG_BYTES,
        attachment_content_type="image/png",
    )

    result = await service.send(db_session, created["id"])

    assert result["total"] == 1
    assert files.downloads == [max(files.files)]
    assert client.upload_calls == [
        {
            "upload_type": "image",
            "filename": "picture.png",
            "content": PNG_BYTES,
            "content_type": "image/png",
        }
    ]
    assert client.send_calls == [
        {
            "target": {"user_id": 99},
            "text": "Hello",
            "attachments": [
                {
                    "type": "image",
                    "payload": {"token": "photo-token-123"},
                }
            ],
            "keyboard": None,
        }
    ]


def test_broadcast_update_accepts_document_attachment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])

    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "1",
                "X-User-Roles": "admin",
                "X-User-Permissions": "system.admin",
            }
        )

        app.state.files_client = FakeFilesClient()

        class _StubUsersClient:
            async def resolve_audience(
                self, items, actor_id=None, *, system_context=False
            ):
                return {
                    "recipients": [],
                    "summary": {"total": 0, "deliverable": 0, "undeliverable": 0},
                }

            async def get_author_context(self, profile_id):
                return {}

            async def get_profile_role_levels(self, profile_ids):
                return {}

            async def get_authorization_context(self, profile_id):
                return {
                    "profile_id": profile_id,
                    "found": True,
                    "is_active": True,
                    "permissions": ["system.admin"],
                    "subdivision_ids": [],
                    "curated_group_ids": [],
                }

            async def close(self):
                return None

        app.state.users_client = _StubUsersClient()

        created = client.post(
            "/api/sender/broadcasts",
            json={
                "title": "Draft",
                "content": "Initial body",
                "target_type": "all_employees",
                "target_ids": [],
                "buttons": [],
            },
        )
        assert created.status_code == 200
        broadcast_id = created.json()["id"]

        update_payload = {
            "title": "Draft",
            "content": "Initial body",
            "target_type": "all_employees",
            "target_ids": [],
            "buttons": [],
        }
        updated = client.put(
            f"/api/sender/broadcasts/{broadcast_id}",
            data={"payload": json.dumps(update_payload), "attachment_type": "document"},
            files={
                "attachment_file": (
                    "report.pdf",
                    b"%PDF-1.4 test document",
                    "application/pdf",
                )
            },
        )
        assert updated.status_code == 200, updated.text

        detail = client.get(f"/api/sender/broadcasts/{broadcast_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["attachment_type"] == "file"
        assert body["attachment"]["delivery_type"] == "file"
        assert body["attachment"]["original_filename"] == "report.pdf"
        assert body["attachment"]["mime_type"] == "application/pdf"
        assert (
            body["attachment"]["url"]
            == f"/api/sender/broadcasts/{broadcast_id}/attachment"
        )

        content = client.get(f"/api/sender/broadcasts/{broadcast_id}/attachment")
        assert content.status_code == 200
        assert content.content == b"%PDF-1.4 test document"
