import pytest
from fastapi.testclient import TestClient

from src.channels.max.client import MaxApiError
from src.main import app

TOKEN = "secret-token"


class FakeMaxClient:
    def __init__(self, chats=None, error=None):
        self.chats = chats or []
        self.error = error
        self.left: list[str] = []

    async def iter_chats(self, **_kwargs):
        if self.error is not None:
            raise self.error
        return self.chats

    async def get_chat(self, chat_id: str):
        if self.error is not None:
            raise self.error
        for chat in self.chats:
            if str(chat.get("chat_id")) == str(chat_id):
                return chat
        raise MaxApiError("MAX API 404: chat.not.found", 404)

    async def leave_chat(self, chat_id: str):
        self.left.append(chat_id)
        return {"success": True}

    async def close(self):
        return None


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    with TestClient(app) as test_client:
        yield test_client


def _headers() -> dict:
    return {"X-Internal-Token": TOKEN}


def test_chats_are_returned_normalized(client):
    app.state.max_client = FakeMaxClient(
        [
            {
                "chat_id": 7788,
                "type": "chat",
                "status": "active",
                "title": "ИКБО-01-24",
                "participants_count": 31,
            }
        ]
    )

    body = client.get("/internal/max/chats", headers=_headers()).json()

    assert body["items"] == [
        {
            "chat_id": "7788",
            "type": "chat",
            "status": "active",
            "title": "ИКБО-01-24",
            "link": "",
            "description": "",
            "participants_count": 31,
            "owner_id": None,
            "last_event_at": None,
            "is_public": False,
        }
    ]


def test_missing_chat_is_a_state_not_a_failure(client):
    """404 от MAX не превращается в 502 — иначе sender-service начал бы ретраить."""
    app.state.max_client = FakeMaxClient([])

    response = client.get("/internal/max/chats/7788", headers=_headers())

    assert response.status_code == 200
    assert response.json() == {"status": "not_found", "chat": None}


def test_unreachable_max_is_reported_as_a_bad_gateway(client):
    app.state.max_client = FakeMaxClient(error=MaxApiError("MAX API 500", 500))

    response = client.get("/internal/max/chats", headers=_headers())

    assert response.status_code == 502


def test_chats_require_the_internal_token(client):
    app.state.max_client = FakeMaxClient([])

    assert client.get("/internal/max/chats").status_code == 403


def test_leaving_a_chat_is_proxied_to_max(client):
    fake = FakeMaxClient([])
    app.state.max_client = fake

    response = client.delete("/internal/max/chats/55/membership", headers=_headers())

    assert response.status_code == 200
    assert fake.left == ["55"]
