import json

import httpx
import pytest

from src.config import Settings
from src.routing import InternalRouter


def make_settings() -> Settings:
    return Settings(
        internal_service_token="secret-token",
        priem_service_internal_url="http://priem.local",
        sender_service_internal_url="http://sender.local",
        users_service_internal_url="http://users.local",
    )


@pytest.mark.asyncio
async def test_forward_callback_hits_sender_service_with_internal_token():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_callback(user_id=123, payload="yes", callback_id="cb1")
    await router.forward_callback(
        user_id=123, payload="yes", callback_id="cb2", chat_id="-70"
    )

    assert len(calls) == 2
    request = calls[0]
    assert str(request.url) == "http://sender.local/internal/callbacks"
    assert request.headers["X-Internal-Token"] == "secret-token"
    # Беседа передаётся как есть, личная переписка -- как null: по этому полю
    # sender-service выбирает между сообщением и всплывающим уведомлением.
    assert json.loads(calls[0].content)["chat_id"] is None
    assert json.loads(calls[1].content)["chat_id"] == "-70"
    await client.aclose()


@pytest.mark.asyncio
async def test_forward_bot_user_registers_student_in_users_service():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_bot_user(
        user={
            "user_id": 42,
            "first_name": "Иван",
            "last_name": "Петров",
            "name": "Иван Петров",
        }
    )

    assert len(calls) == 1
    request = calls[0]
    assert str(request.url) == "http://users.local/internal/bot-users"
    assert request.headers["X-Internal-Token"] == "secret-token"
    import json

    body = json.loads(request.content)
    assert body["max_user_id"] == 42
    assert body["surname"] == "Петров"
    assert body["first_name"] == "Иван"
    await client.aclose()


@pytest.mark.asyncio
async def test_forward_bot_user_ignores_missing_user_id():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_bot_user(user={"name": "no id"})

    assert calls == []
    await client.aclose()


@pytest.mark.asyncio
async def test_forward_messenger_identity_is_bounded_and_trimmed():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_messenger_identity(
        user={
            "user_id": 42,
            "first_name": " Дарья ",
            "last_name": " Иванова ",
            "username": " dasha ",
        }
    )
    await router.forward_messenger_identity(user={"user_id": True, "name": "bad"})
    await router.forward_messenger_identity(user={"user_id": 2**63, "name": "bad"})

    assert len(calls) == 1
    body = json.loads(calls[0].content)
    assert str(calls[0].url) == "http://users.local/internal/messenger-identities"
    assert body == {
        "user_id": 42,
        "first_name": "Дарья",
        "last_name": "Иванова",
        "display_name": "Дарья Иванова",
        "username": "dasha",
    }
    await client.aclose()


@pytest.mark.asyncio
async def test_forward_bot_command_hits_priem_service():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_bot_command(command="/stats", target={"chat_id": "1"})

    assert str(calls[0].url) == "http://priem.local/internal/bot-commands"
    await client.aclose()


@pytest.mark.asyncio
async def test_sender_commands_isolate_report_from_public_commands():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "ok"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_sender_command(
        command="/help@iris_bot", target={"user_id": 1}, user_id=1
    )
    await router.forward_sender_command(
        command="/report recent", target={"user_id": 1}, user_id=1
    )

    assert [str(call.url) for call in calls] == [
        "http://sender.local/internal/user-bot-commands",
        "http://sender.local/internal/bot-commands",
    ]
    await client.aclose()


@pytest.mark.asyncio
async def test_forward_swallows_downstream_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_bot_started(user={"user_id": 1})
    await client.aclose()


@pytest.mark.asyncio
async def test_forward_swallows_connection_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = InternalRouter(make_settings(), client=client)

    await router.forward_inbound_message(
        target={"user_id": 1}, text="hi", raw_message={}
    )
    await client.aclose()


@pytest.mark.asyncio
async def test_callback_forwards_display_name_and_topic_separately_from_actor_id():
    calls=[]
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request:(calls.append(request) or httpx.Response(200,json={})))) as http:
        router=InternalRouter(make_settings(),channel="telegram",client=http)
        await router.forward_callback(user_id=123,payload="yes",callback_id="cb",chat_id="-70",actor_name="Иван Петров",thread_id=9)
    body=json.loads(calls[0].content)
    assert body["user_id"]==123 and body["channel"]=="telegram"
    assert body["actor_name"]=="Иван Петров" and body["thread_id"]==9
