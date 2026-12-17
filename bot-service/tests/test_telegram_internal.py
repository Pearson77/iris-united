
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.channels.telegram.client import TelegramClient
from src.main import app

TOKEN = "secret-token"


class FakeBot:

    def __init__(self):
        self.calls = []
        self.session = SimpleNamespace(close=self._noop)

    async def _noop(self):
        return None

    def _record(self, name, kwargs, *, message_id=1):
        self.calls.append((name, kwargs))
        return SimpleNamespace(
            message_id=message_id,
            chat=SimpleNamespace(id=kwargs.get("chat_id")),
            date="2026-08-03",
            photo=[SimpleNamespace(file_id="photo-file-id")],
            video=None,
            document=None,
            audio=None,
            animation=None,
            voice=None,
        )

    async def send_message(self, **kwargs):
        return self._record("send_message", kwargs)

    async def send_photo(self, **kwargs):
        return self._record("send_photo", kwargs)

    async def send_video(self, **kwargs):
        return self._record("send_video", kwargs)

    async def send_document(self, **kwargs):
        return self._record("send_document", kwargs)

    async def edit_message_text(self, **kwargs):
        return self._record("edit_message_text", kwargs)

    async def edit_message_caption(self, **kwargs):
        return self._record("edit_message_caption", kwargs)

    async def delete_message(self, **kwargs):
        self.calls.append(("delete_message", kwargs))
        return True

    async def answer_callback_query(self, **kwargs):
        self.calls.append(("answer_callback_query", kwargs))
        return True


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    with TestClient(app) as test_client:
        app.state.telegram_client = TelegramClient(FakeBot())
        yield test_client


def _calls(name: str) -> list[dict]:
    return [
        kwargs
        for called, kwargs in app.state.telegram_client.bot.calls
        if called == name
    ]


def _headers() -> dict:
    return {"X-Internal-Token": TOKEN}


def test_health_reports_the_token_and_webhook_state(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    telegram = body["channels"]["telegram"]
    assert telegram["token_configured"] is False
    assert telegram["error"] == "TELEGRAM_BOT_TOKEN не задан"

    assert telegram["webhook"]["configured"] is False


def test_startup_does_not_block_on_an_unreachable_bot_api(monkeypatch):
    import asyncio

    from src import main

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "@iris_from_env")
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)

    async def _never_returns(_app):
        await asyncio.sleep(3600)

    monkeypatch.setattr(main, "_bootstrap_bots", _never_returns)

    with TestClient(app) as test_client:
        body = test_client.get("/health").json()
        assert body["status"] == "ok"
        assert body["channels"]["telegram"]["token_configured"] is True
        assert body["channels"]["telegram"]["bot_username"] == "iris_from_env"


def test_internal_requires_the_shared_token(client):
    response = client.post(
        "/internal/telegram/messages", json={"target": {"user_id": 1}, "text": "hi"}
    )
    assert response.status_code == 403


def test_send_message(client):
    response = client.post(
        "/internal/telegram/messages",
        json={"target": {"user_id": 42}, "text": "<b>Привет</b>"},
        headers=_headers(),
    )
    assert response.status_code == 200
    assert response.json()["responses"][0]["message_id"] == 1
    sent = _calls("send_message")[0]
    assert sent["chat_id"] == 42
    assert sent["text"] == "<b>Привет</b>"


def test_send_message_accepts_the_max_shaped_keyboard(client):
    client.post(
        "/internal/telegram/messages",
        json={
            "target": {"user_id": 42},
            "text": "Это вы?",
            "keyboard": [
                {
                    "type": "inline_keyboard",
                    "payload": {
                        "buttons": [
                            [
                                {
                                    "type": "callback",
                                    "text": "Да",
                                    "payload": "login:confirm:1",
                                }
                            ]
                        ]
                    },
                }
            ],
            "retry_on_attachment_not_ready": True,
        },
        headers=_headers(),
    )
    markup = _calls("send_message")[0]["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "login:confirm:1"


def test_send_message_with_a_cached_file_id_uses_the_media_method(client):
    client.post(
        "/internal/telegram/messages",
        json={
            "target": {"user_id": 42},
            "text": "С картинкой",
            "attachments": [{"type": "image", "payload": {"file_id": "cached-id"}}],
        },
        headers=_headers(),
    )
    photo = _calls("send_photo")[0]
    assert photo["photo"] == "cached-id"
    assert photo["caption"] == "С картинкой"


def test_long_text_with_media_falls_back_to_a_separate_message(client):
    client.post(
        "/internal/telegram/messages",
        json={
            "target": {"user_id": 42},
            "text": "д" * 2000,
            "attachments": [{"type": "image", "payload": {"file_id": "cached-id"}}],
        },
        headers=_headers(),
    )
    assert _calls("send_photo")[0]["caption"] is None
    assert len(_calls("send_message")) == 1


def test_send_with_file_returns_the_reusable_file_id(client):
    response = client.post(
        "/internal/telegram/messages/with-file",
        data={
            "target": json.dumps({"user_id": 42}),
            "text": "Файл",
            "attachment_type": "image",
        },
        files={"file": ("pic.png", b"bytes", "image/png")},
        headers=_headers(),
    )
    assert response.status_code == 200
    assert response.json()["file_id"] == "photo-file-id"
    assert len(_calls("send_photo")) == 1


def test_edit_requires_chat_id(client):
    missing = client.put(
        "/internal/telegram/messages/7", json={"text": "новый"}, headers=_headers()
    )
    assert missing.status_code == 422

    ok = client.put(
        "/internal/telegram/messages/7",
        params={"chat_id": "42"},
        json={"text": "новый"},
        headers=_headers(),
    )
    assert ok.status_code == 200
    edited = _calls("edit_message_text")[0]
    assert (edited["chat_id"], edited["message_id"], edited["text"]) == (42, 7, "новый")


def test_edit_with_empty_attachments_clears_the_keyboard(client):
    client.put(
        "/internal/telegram/messages/7",
        params={"chat_id": "42"},
        json={"text": "готово", "attachments": []},
        headers=_headers(),
    )
    assert _calls("edit_message_text")[0]["reply_markup"] is None


def test_delete_requires_chat_id(client):
    assert (
        client.delete("/internal/telegram/messages/7", headers=_headers()).status_code
        == 422
    )
    ok = client.delete(
        "/internal/telegram/messages/7", params={"chat_id": "42"}, headers=_headers()
    )
    assert ok.status_code == 200
    assert _calls("delete_message")[0] == {"chat_id": 42, "message_id": 7}


def test_answer_callback_also_edits_the_source_message(client):
    response = client.post(
        "/internal/telegram/callbacks/q7:42:11/answer",
        json={
            "notification": "Готово",
            "message": {"text": "✅ Привязан", "attachments": []},
        },
        headers=_headers(),
    )
    assert response.status_code == 200
    assert _calls("answer_callback_query")[0]["text"] == "Готово"
    edited = _calls("edit_message_text")[0]
    assert (edited["chat_id"], edited["message_id"]) == (42, 11)
    assert edited["reply_markup"] is None


def test_answer_callback_without_a_message_only_acknowledges(client):
    client.post(
        "/internal/telegram/callbacks/q7:42:11/answer",
        json={"notification": "ok"},
        headers=_headers(),
    )
    assert len(_calls("answer_callback_query")) == 1
    assert _calls("edit_message_text") == []
