
import pytest
from fastapi.testclient import TestClient

from src.main import app


VIEWER = {"X-User-Permissions": "bots.view.global", "X-User-Id": "7"}
MANAGER = {"X-User-Permissions": "bots.manage.global", "X-User-Id": "7"}
STRANGER = {"X-User-Permissions": "broadcasts.view.global", "X-User-Id": "8"}


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_listing_requires_a_bots_permission(client):
    assert client.get("/api/bot/webhooks", headers=STRANGER).status_code == 403
    assert client.get("/api/bot/webhooks").status_code == 403


def test_listing_returns_both_channels_without_the_secret(client):
    response = client.get("/api/bot/webhooks", headers=VIEWER)
    assert response.status_code == 200
    items = response.json()["items"]
    assert {item["channel"] for item in items} == {"max", "telegram"}
    for item in items:
        assert item["secret_set"] is True
        assert "secret" not in item


def test_a_viewer_may_not_change_anything(client):
    assert (
        client.put(
            "/api/bot/webhooks/max",
            json={"url": "https://evil.example"},
            headers=VIEWER,
        ).status_code
        == 403
    )
    assert (
        client.post("/api/bot/webhooks/max/register", headers=VIEWER).status_code == 403
    )
    assert client.delete("/api/bot/webhooks/max", headers=VIEWER).status_code == 403


def test_an_unknown_channel_is_404(client):
    assert (
        client.put(
            "/api/bot/webhooks/whatsapp", json={"url": "https://x.ru"}, headers=MANAGER
        ).status_code
        == 404
    )


def test_saving_without_a_database_reports_it_instead_of_500(client):
    response = client.put(
        "/api/bot/webhooks/max",
        json={"url": "https://example.ru/api/bot/webhook"},
        headers=MANAGER,
    )
    assert response.status_code == 503
    assert "DATABASE_URL" in response.json()["detail"]


def test_a_storage_failure_is_reported_verbatim_not_as_a_missing_variable(
    client, monkeypatch
):
    from src.services.webhook_service import WebhookSettings

    settings: WebhookSettings = client.app.state.webhook_settings
    monkeypatch.setattr(
        settings, "storage_error", "Схема bot недоступна: connection refused"
    )

    listed = client.get("/api/bot/webhooks", headers=VIEWER).json()
    assert listed["storage_error"] == "Схема bot недоступна: connection refused"

    saved = client.put(
        "/api/bot/webhooks/max", json={"url": "https://example.ru"}, headers=MANAGER
    )
    assert saved.status_code == 503
    assert saved.json()["detail"] == "Схема bot недоступна: connection refused"


def test_registering_without_a_url_is_a_400(client):
    assert (
        client.post("/api/bot/webhooks/telegram/register", headers=MANAGER).status_code
        == 400
    )


def test_remote_subscriptions_are_normalized_and_deletable(client):
    class MaxClientStub:
        def __init__(self):
            self.items = [
                {
                    "url": "https://example.ru/api/bot/webhook",
                    "time": 123,
                    "update_types": ["message_created"],
                }
            ]

        async def list_webhooks(self):
            return {"subscriptions": list(self.items)}

        async def delete_webhook(self, url):
            self.items = [item for item in self.items if item["url"] != url]

    stub = MaxClientStub()
    client.app.state.webhook_admin.max_client = stub

    listed = client.get("/api/bot/webhooks/max/remote", headers=VIEWER)
    assert listed.status_code == 200
    assert listed.json()["subscriptions"] == [
        {
            "url": "https://example.ru/api/bot/webhook",
            "update_types": ["message_created"],
            "created_at": 123,
            "pending_update_count": 0,
            "last_error": "",
        }
    ]

    deleted = client.delete(
        "/api/bot/webhooks/max/remote",
        params={"url": "https://example.ru/api/bot/webhook"},
        headers=MANAGER,
    )
    assert deleted.status_code == 200
    assert deleted.json()["subscriptions"] == []
