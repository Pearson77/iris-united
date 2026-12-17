from __future__ import annotations

import json

import httpx
import pytest

from src.channels.max.chats import normalize_chat
from src.channels.max.client import MaxApiError, MaxClient
from src.channels.max.handlers import dispatch
from src.channels.max.parser import build_update_key
from src.config import Settings
from src.routing import InternalRouter


def make_client(handler) -> MaxClient:
    return MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )


def make_settings() -> Settings:
    return Settings(
        internal_service_token="secret-token",
        priem_service_internal_url="http://priem.local",
        sender_service_internal_url="http://sender.local",
        users_service_internal_url="http://users.local",
    )


def test_normalize_chat_converts_event_time_and_missing_fields():
    chat = normalize_chat(
        {
            "chat_id": 7788,
            "type": "chat",
            "status": "active",
            "title": "ИКБО-01-24",
            "participants_count": 31,
            "owner_id": 42,
            "last_event_time": 1_700_000_000_000,
        }
    )

    assert chat["chat_id"] == "7788"
    assert chat["participants_count"] == 31
    assert chat["last_event_at"].startswith("2023-11-14T")
    # Отсутствующие у MAX поля превращаются в пустые значения, а не в None:
    # sender-service кладёт их в NOT NULL-колонки как есть.
    assert chat["link"] == ""
    assert chat["description"] == ""
    assert chat["is_public"] is False


@pytest.mark.asyncio
async def test_iter_chats_walks_pages_until_marker_runs_out():
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if "marker=" in str(request.url):
            return httpx.Response(200, json={"chats": [{"chat_id": 2}]})
        return httpx.Response(200, json={"chats": [{"chat_id": 1}], "marker": 99})

    client = make_client(handler)
    try:
        chats = await client.iter_chats(page_size=1)
    finally:
        await client.close()

    assert [chat["chat_id"] for chat in chats] == [1, 2]
    assert urls == [
        "https://platform-api.max.ru/chats?count=1",
        "https://platform-api.max.ru/chats?count=1&marker=99",
    ]


@pytest.mark.asyncio
async def test_iter_chats_stops_when_marker_repeats():
    """Повтор marker не должен превращать обход в бесконечный цикл."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"chats": [{"chat_id": 1}], "marker": 5})

    client = make_client(handler)
    try:
        chats = await client.iter_chats()
    finally:
        await client.close()

    assert len(calls) == 2
    assert len(chats) == 2


@pytest.mark.asyncio
async def test_get_chat_error_carries_the_status_code():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"code": "chat.not.found"})

    client = make_client(handler)
    try:
        with pytest.raises(MaxApiError) as exc_info:
            await client.get_chat("404")
    finally:
        await client.close()

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_leave_chat_calls_the_membership_endpoint():
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"success": True})

    client = make_client(handler)
    try:
        await client.leave_chat("55")
    finally:
        await client.close()

    assert captured["method"] == "DELETE"
    assert captured["url"] == "https://platform-api.max.ru/chats/55/members/me"


def test_build_update_key_separates_chat_events():
    key = build_update_key(
        {
            "update_type": "bot_added",
            "chat_id": 7788,
            "timestamp": 1700000000,
            "user": {"user_id": 42},
        }
    )
    assert key == "chat_7788_bot_added_1700000000_42"


class _RecordingRouter(InternalRouter):
    def __init__(self) -> None:
        super().__init__(make_settings(), client=httpx.AsyncClient())
        self.events: list[dict] = []

    async def forward_chat_event(self, **kwargs) -> None:  # type: ignore[override]
        self.events.append(kwargs)


class _StubMaxClient:
    def __init__(self, chat: dict | None = None, error: Exception | None = None):
        self.chat = chat
        self.error = error
        self.calls: list[str] = []

    async def get_chat(self, chat_id: str) -> dict:
        self.calls.append(chat_id)
        if self.error is not None:
            raise self.error
        return self.chat or {}


@pytest.mark.asyncio
async def test_bot_added_forwards_the_full_chat():
    router = _RecordingRouter()
    max_client = _StubMaxClient(
        {"chat_id": 7788, "title": "ИКБО-01-24", "type": "chat"}
    )

    await dispatch(
        {
            "update_type": "bot_added",
            "chat_id": 7788,
            "user": {"user_id": 42, "name": "Иван Петров"},
        },
        router,
        make_settings(),
        max_client,
    )
    await router.close()

    assert max_client.calls == ["7788"]
    assert len(router.events) == 1
    event = router.events[0]
    assert event["event"] == "bot_added"
    assert event["chat_id"] == "7788"
    assert event["chat"]["title"] == "ИКБО-01-24"


@pytest.mark.asyncio
async def test_bot_removed_does_not_read_the_chat_back():
    """Из беседы бота уже выкинули — читать её больше не у кого."""
    router = _RecordingRouter()
    max_client = _StubMaxClient()

    await dispatch(
        {"update_type": "bot_removed", "chat_id": 7788, "user": {"user_id": 42}},
        router,
        make_settings(),
        max_client,
    )
    await router.close()

    assert max_client.calls == []
    assert router.events[0] == {
        "event": "bot_removed",
        "chat_id": "7788",
        "chat": None,
        "user": {"user_id": 42},
        "title": "",
    }


@pytest.mark.asyncio
async def test_chat_event_survives_an_unreadable_chat():
    router = _RecordingRouter()
    max_client = _StubMaxClient(error=MaxApiError("MAX API 502", 502))

    await dispatch(
        {"update_type": "bot_added", "chat_id": 7788, "user": {}},
        router,
        make_settings(),
        max_client,
    )
    await router.close()

    assert router.events[0]["chat"] is None


@pytest.mark.asyncio
async def test_chat_title_changed_carries_the_new_title():
    router = _RecordingRouter()

    await dispatch(
        {
            "update_type": "chat_title_changed",
            "chat_id": 7788,
            "title": "ИКБО-01-25",
            "user": {"user_id": 42},
        },
        router,
        make_settings(),
        None,
    )
    await router.close()

    assert router.events[0]["title"] == "ИКБО-01-25"


@pytest.mark.asyncio
async def test_chat_event_without_chat_id_is_dropped():
    router = _RecordingRouter()

    await dispatch(
        {"update_type": "bot_added", "user": {"user_id": 42}},
        router,
        make_settings(),
        None,
    )
    await router.close()

    assert router.events == []


@pytest.mark.asyncio
async def test_forward_chat_event_posts_to_sender_service():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_chat_event(
        event="bot_added", chat_id="7788", chat={"chat_id": "7788"}, user={}, title=""
    )

    assert str(calls[0].url) == "http://sender.local/internal/chat-events"
    assert calls[0].headers["X-Internal-Token"] == "secret-token"
    assert json.loads(calls[0].read())["event"] == "bot_added"
    await client.aclose()
