
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import src.routers.webhook as webhook_module
from src.main import app


SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


def _update(text: str = "Иванов Иван Иванович", update_id: int = 11) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 7,
            "date": int(datetime.now(timezone.utc).timestamp()),
            "chat": {"id": 5, "type": "private"},
            "from": {"id": 5, "is_bot": False, "first_name": "Иван"},
            "text": text,
        },
    }


class FakeInternalRouter:
    def __init__(self) -> None:
        self.inbound: list[dict] = []

    async def close(self) -> None:
        pass

    async def forward_inbound_message(self, *, target, text, raw_message):
        self.inbound.append({"target": target, "text": text})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    with TestClient(app) as test_client:
        yield test_client


def test_rejects_an_update_without_the_secret(client):
    response = client.post("/api/bot/webhook/telegram", json=_update())
    assert response.status_code == 403


def test_rejects_an_update_with_the_wrong_secret(client):
    response = client.post(
        "/api/bot/webhook/telegram", json=_update(), headers={SECRET_HEADER: "wrong"}
    )
    assert response.status_code == 403


def test_forwards_a_verified_update_to_sender_service(client, monkeypatch):
    fake = FakeInternalRouter()

    from src.channels.telegram.dispatcher import build_dispatcher
    from src.config import get_settings

    app.state.telegram_dispatcher = build_dispatcher(fake, get_settings())

    response = client.post(
        "/api/bot/webhook/telegram",
        json=_update(),
        headers={SECRET_HEADER: "tg-secret"},
    )
    assert response.status_code == 200
    assert fake.inbound == [{"target": {"user_id": 5}, "text": "Иванов Иван Иванович"}]


def test_answers_200_even_when_a_handler_raises(client, monkeypatch):

    async def boom(*_args, **_kwargs):
        raise RuntimeError("handler exploded")

    monkeypatch.setattr(webhook_module, "feed_update", boom)
    response = client.post(
        "/api/bot/webhook/telegram",
        json=_update(),
        headers={SECRET_HEADER: "tg-secret"},
    )
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_a_legacy_disabled_flag_does_not_drop_the_update(client):
    fake = FakeInternalRouter()
    from src.channels.telegram.dispatcher import build_dispatcher
    from src.config import get_settings

    app.state.telegram_dispatcher = build_dispatcher(fake, get_settings())
    app.state.webhook_settings.get("telegram").enabled = False
    try:
        response = client.post(
            "/api/bot/webhook/telegram",
            json=_update(),
            headers={SECRET_HEADER: "tg-secret"},
        )
    finally:
        app.state.webhook_settings.get("telegram").enabled = True

    assert response.status_code == 200
    assert fake.inbound == [{"target": {"user_id": 5}, "text": "Иванов Иван Иванович"}]
