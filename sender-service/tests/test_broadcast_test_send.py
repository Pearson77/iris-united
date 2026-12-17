from __future__ import annotations

import os

from fastapi.testclient import TestClient

from src.main import app


from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM


class _StubUsersClient:

    def __init__(
        self, max_user_id: int | None, telegram_user_id: int | None = None
    ) -> None:
        self.max_user_id = max_user_id
        self.telegram_user_id = telegram_user_id
        self.requested_profile_ids: list[int] = []

    async def broadcast_delivery_eligibility(self, targets, actor_id=None, *, system_context=False):
        return [{"allowed": True, "reason": ""} for _ in targets]

    async def resolve_audience(self, items, actor_id=None, *, system_context=False):
        return {
            "recipients": [],
            "summary": {"total": 0, "deliverable": 0, "undeliverable": 0},
        }

    async def get_author_context(self, profile_id):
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

    async def get_profile_messenger_ids(self, profile_id):
        self.requested_profile_ids.append(profile_id)
        return {CHANNEL_MAX: self.max_user_id, CHANNEL_TELEGRAM: self.telegram_user_id}

    async def get_profile_max_user_id(self, profile_id):
        return (await self.get_profile_messenger_ids(profile_id))[CHANNEL_MAX]

    async def close(self):
        return None


class _StubMaxClient:

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_message(self, recipient, text, attachments=None, keyboard=None):
        self.sent.append({"recipient": recipient, "text": text})
        return {"message": {"mid": "test-mid-1"}}

    async def close(self):
        return None


def _create_draft(client: TestClient) -> int:
    created = client.post(
        "/api/sender/broadcasts",
        json={
            "title": "Draft",
            "content": "Hello",
            "target_type": "all_employees",
            "target_ids": [],
            "buttons": [],
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def test_test_send_delivers_to_acting_employee_dm(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "77",
                "X-User-Permissions": "system.admin",
            }
        )
        app.state.users_client = _StubUsersClient(max_user_id=555)
        max_client = _StubMaxClient()
        app.state.max_client = max_client

        broadcast_id = _create_draft(client)
        resp = client.post(f"/api/sender/broadcasts/{broadcast_id}/test-send")

        assert resp.status_code == 200, resp.text

        assert resp.json()["max_user_id"] == 555
        assert app.state.users_client.requested_profile_ids == [77]
        assert max_client.sent == [{"recipient": {"user_id": 555}, "text": "Hello"}]


def test_test_send_blocked_when_profile_has_no_messenger_id(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "77",
                "X-User-Permissions": "system.admin",
            }
        )
        app.state.users_client = _StubUsersClient(
            max_user_id=None, telegram_user_id=None
        )
        max_client = _StubMaxClient()
        app.state.max_client = max_client

        broadcast_id = _create_draft(client)
        resp = client.post(f"/api/sender/broadcasts/{broadcast_id}/test-send")

        assert resp.status_code == 400

        assert max_client.sent == []


def test_test_send_goes_to_every_bound_messenger(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "77",
                "X-User-Permissions": "system.admin",
            }
        )
        app.state.users_client = _StubUsersClient(max_user_id=555, telegram_user_id=999)
        max_client = _StubMaxClient()
        telegram_client = _StubMaxClient()
        app.state.max_client = max_client
        app.state.telegram_client = telegram_client

        broadcast_id = _create_draft(client)
        resp = client.post(f"/api/sender/broadcasts/{broadcast_id}/test-send")

        assert resp.status_code == 200, resp.text
        assert max_client.sent == [{"recipient": {"user_id": 555}, "text": "Hello"}]
        assert telegram_client.sent == [
            {"recipient": {"user_id": 999}, "text": "Hello"}
        ]
        channels = {d["channel"] for d in resp.json()["deliveries"]}
        assert channels == {"max", "telegram"}


def test_test_send_works_for_a_telegram_only_profile(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "77",
                "X-User-Permissions": "system.admin",
            }
        )
        app.state.users_client = _StubUsersClient(
            max_user_id=None, telegram_user_id=999
        )
        max_client = _StubMaxClient()
        telegram_client = _StubMaxClient()
        app.state.max_client = max_client
        app.state.telegram_client = telegram_client

        broadcast_id = _create_draft(client)
        resp = client.post(f"/api/sender/broadcasts/{broadcast_id}/test-send")

        assert resp.status_code == 200, resp.text
        assert max_client.sent == []
        assert telegram_client.sent == [
            {"recipient": {"user_id": 999}, "text": "Hello"}
        ]


def test_test_send_requires_identifiable_actor(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    with TestClient(app) as client:
        client.headers.update(
            {
                "X-User-Name": "admin",
                "X-User-Id": "77",
                "X-User-Permissions": "system.admin",
            }
        )
        app.state.users_client = _StubUsersClient(max_user_id=555)
        max_client = _StubMaxClient()
        app.state.max_client = max_client

        broadcast_id = _create_draft(client)

        client.headers.pop("X-User-Id")
        resp = client.post(f"/api/sender/broadcasts/{broadcast_id}/test-send")

        assert resp.status_code in (400, 403)
        assert max_client.sent == []


def test_creating_a_broadcast_requires_an_identifiable_author(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    with TestClient(app) as client:
        client.headers.update(
            {"X-User-Name": "admin", "X-User-Permissions": "system.admin"}
        )
        app.state.users_client = _StubUsersClient(max_user_id=555)
        app.state.max_client = _StubMaxClient()

        created = client.post(
            "/api/sender/broadcasts",
            json={
                "title": "T",
                "content": "C",
                "target_type": "all_employees",
                "target_ids": [],
                "buttons": [],
            },
        )
        assert created.status_code == 401
