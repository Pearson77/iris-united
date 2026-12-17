from __future__ import annotations

from fastapi.testclient import TestClient

from src.main import app


SUPERUSER = {"X-User-Name": "admin", "X-User-Permissions": "system.admin"}
SENDER = {"X-User-Name": "clerk", "X-User-Permissions": "audit.actions.view.global"}


def test_health():
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200 and r.json()["status"] == "ok"


def test_webhook_logs_requires_superuser():
    with TestClient(app) as client:
        assert client.get("/bot-hooks").status_code == 403
        assert client.get("/bot-hooks", headers=SUPERUSER).status_code == 200
        hooks = {
            "X-User-Name": "auditor",
            "X-User-Permissions": "audit.bot_hooks.view.global",
        }
        assert client.get("/bot-hooks", headers=hooks).status_code == 200


def test_action_logs_allows_sender_and_superuser():
    with TestClient(app) as client:
        assert client.get("/action-logs").status_code == 403
        assert client.get("/action-logs", headers=SENDER).status_code == 200
        assert client.get("/action-logs", headers=SUPERUSER).status_code == 200


def test_raw_system_logs_endpoint_is_removed():
    with TestClient(app) as client:
        assert client.get("/system-logs", headers=SUPERUSER).status_code == 404
        assert client.get("/webhook-logs", headers=SUPERUSER).status_code == 404


def test_entity_history_requires_the_internal_token(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "s3cret")
    query = "/internal/action-logs/entity?service=events&entity_type=event&entity_id=1"
    with TestClient(app) as client:
        assert client.get(query).status_code == 403
        response = client.get(query, headers={"X-Internal-Token": "s3cret"})
        assert response.status_code == 200
