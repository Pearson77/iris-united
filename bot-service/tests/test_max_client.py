from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from src.channels.max.client import MaxApiError, MaxClient


@pytest.mark.asyncio
async def test_send_message_places_keyboard_in_attachments():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = request.read().decode("utf-8")
        return httpx.Response(200, json={"ok": True})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        await client.send_message(
            {"user_id": 123},
            "Hello",
            keyboard=[
                [
                    {
                        "type": "callback",
                        "text": "Button",
                        "payload": "payload",
                        "intent": "default",
                    }
                ]
            ],
        )
    finally:
        await client.close()

    assert captured["url"] == "https://platform-api.max.ru/messages?user_id=123"
    assert '"attachments"' in captured["json"]
    assert '"inline_keyboard"' in captured["json"]
    assert '"keyboard"' not in captured["json"]


@pytest.mark.asyncio
async def test_send_message_keeps_prebuilt_inline_keyboard_attachment():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = request.read().decode("utf-8")
        return httpx.Response(200, json={"ok": True})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        await client.send_message(
            {"user_id": 123},
            "Hello",
            keyboard=[
                {
                    "type": "inline_keyboard",
                    "payload": {
                        "buttons": [
                            [
                                {
                                    "type": "callback",
                                    "text": "Button",
                                    "payload": "payload",
                                    "intent": "default",
                                }
                            ]
                        ]
                    },
                }
            ],
        )
    finally:
        await client.close()

    assert captured["json"].count('"inline_keyboard"') == 1


@pytest.mark.asyncio
async def test_send_message_does_not_mutate_attachments_list():
    captured: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.read().decode("utf-8"))
        return httpx.Response(200, json={"ok": True})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    attachments = [{"type": "image", "payload": {"photos": {"photoIds": "photo-123"}}}]
    keyboard = [
        [
            {
                "type": "callback",
                "text": "Button",
                "payload": "payload",
                "intent": "default",
            }
        ]
    ]

    try:
        await client.send_message(
            {"user_id": 123}, "Hello", attachments=attachments, keyboard=keyboard
        )
        await client.send_message(
            {"user_id": 123}, "Hello", attachments=attachments, keyboard=keyboard
        )
    finally:
        await client.close()

    assert len(captured) == 2
    assert captured[0].count('"inline_keyboard"') == 1
    assert captured[1].count('"inline_keyboard"') == 1
    assert attachments == [
        {"type": "image", "payload": {"photos": {"photoIds": "photo-123"}}}
    ]


@pytest.mark.asyncio
async def test_edit_message_uses_put_with_message_id():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["json"] = request.read().decode("utf-8")
        return httpx.Response(200, json={"ok": True})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        await client.edit_message("mid-123", "Updated")
    finally:
        await client.close()

    assert captured["method"] == "PUT"
    assert captured["url"] == "https://platform-api.max.ru/messages?message_id=mid-123"
    assert '"text":"Updated"' in captured["json"]


@pytest.mark.asyncio
async def test_upload_media_fetches_upload_url_and_posts_file():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/uploads":
            return httpx.Response(200, json={"url": "https://upload.example/upload.do"})
        body = request.read().decode("utf-8", errors="ignore")
        assert "multipart/form-data" in request.headers.get("content-type", "")
        assert "data" in body
        return httpx.Response(200, json={"token": "token-123"})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        result = await client.upload_media(
            "image",
            filename="picture.png",
            content=b"\x89PNG\r\n\x1a\n" + b"0" * 16,
            content_type="image/png",
        )
    finally:
        await client.close()

    assert calls == [
        "https://platform-api.max.ru/uploads?type=image",
        "https://upload.example/upload.do",
    ]
    assert result["token"] == "token-123"


@pytest.mark.asyncio
async def test_upload_media_normalizes_photos_map_into_token():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/uploads":
            return httpx.Response(
                200,
                json={
                    "url": "https://upload.example/uploadImage?apiToken=cdn-auth&photoIds=abc"
                },
            )
        return httpx.Response(200, json={"photos": {"abc": {"token": "photo-token-1"}}})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        result = await client.upload_media(
            "image",
            filename="picture.png",
            content=b"\x89PNG\r\n\x1a\n" + b"0" * 16,
            content_type="image/png",
        )
    finally:
        await client.close()

    assert result["token"] == "photo-token-1"
    assert result["photos"] == {"abc": {"token": "photo-token-1"}}


@pytest.mark.asyncio
async def test_upload_media_without_any_token_returns_no_token_key():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/uploads":
            return httpx.Response(
                200, json={"url": "https://upload.example/upload.do?apiToken=cdn-auth"}
            )
        return httpx.Response(200, json={"photos": {"abc": {"width": 100}}})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        result = await client.upload_media(
            "image",
            filename="picture.png",
            content=b"\x89PNG\r\n\x1a\n" + b"0" * 16,
            content_type="image/png",
        )
    finally:
        await client.close()

    assert "token" not in result


@pytest.mark.asyncio
async def test_send_with_attachment_retry_retries_attachment_not_ready(monkeypatch):
    calls: list[str] = []
    sleep = AsyncMock()
    monkeypatch.setattr("src.channels.max.client.asyncio.sleep", sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) < 3:
            return httpx.Response(400, json={"error": "attachment.not.ready"})
        return httpx.Response(200, json={"ok": True})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        result = await client.send_with_attachment_retry(
            {"user_id": 123},
            "Daily report",
            attachments=[{"type": "image", "payload": {"token": "photo-token"}}],
        )
    finally:
        await client.close()

    assert result == {"ok": True}
    assert calls == [
        "https://platform-api.max.ru/messages?user_id=123",
        "https://platform-api.max.ru/messages?user_id=123",
        "https://platform-api.max.ru/messages?user_id=123",
    ]
    assert [call.args[0] for call in sleep.await_args_list] == [1.0, 2.0]


@pytest.mark.asyncio
async def test_set_my_commands_patches_me_with_commands():
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "json": json.loads(request.read().decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"user_id": 1, "commands": []})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    commands = [
        {"name": "bak", "description": "Статистика по бакалавриату (бюджет)"},
        {"name": "full", "description": "Все выгрузки сразу (4 PNG)"},
    ]
    try:
        await client.set_my_commands(commands)
    finally:
        await client.close()

    assert captured == [
        {
            "method": "PATCH",
            "url": "https://platform-api.max.ru/me/commands",
            "json": {"commands": []},
        },
        {
            "method": "PATCH",
            "url": "https://platform-api.max.ru/me/commands",
            "json": {"commands": commands},
        },
    ]


@pytest.mark.asyncio
async def test_set_my_commands_only_clears_when_new_list_is_empty():
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.read().decode("utf-8")))
        return httpx.Response(200, json={"commands": []})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )
    try:
        result = await client.set_my_commands([])
    finally:
        await client.close()

    assert result == {"commands": []}
    assert requests == [{"commands": []}]


@pytest.mark.asyncio
async def test_edit_my_info_can_update_and_remove_profile_photo():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.read().decode("utf-8")))
        return httpx.Response(200, json={"user_id": 1})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )
    try:
        await client.edit_my_info(
            name="ИРИС", description="Описание", photo={"token": "photo-1"}, include_photo=True
        )
        await client.remove_my_profile_photo()
    finally:
        await client.close()

    assert bodies == [
        {"name": "ИРИС", "description": "Описание", "photo": {"token": "photo-1"}},
        {"photo": None},
    ]


@pytest.mark.asyncio
async def test_set_my_profile_photo_passes_upload_content_by_keyword():
    client = MaxClient(token="token")

    async def upload_media(
        upload_type: str,
        *,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ) -> dict[str, str]:
        assert upload_type == "image"
        assert filename == "avatar.png"
        assert content == b"png-bytes"
        assert content_type == "image/png"
        return {"token": "photo-1"}

    client.upload_media = upload_media  # type: ignore[method-assign]
    client.edit_my_info = AsyncMock(  # type: ignore[method-assign]
        return_value={"full_avatar_url": "https://cdn.example/avatar.png"}
    )
    try:
        result = await client.set_my_profile_photo(
            b"png-bytes", filename="avatar.png", content_type="image/png"
        )
    finally:
        await client.close()

    client.edit_my_info.assert_awaited_once_with(  # type: ignore[attr-defined]
        photo={"token": "photo-1"}, include_photo=True
    )
    assert result["full_avatar_url"] == "https://cdn.example/avatar.png"


@pytest.mark.asyncio
async def test_answer_callback_sends_the_notification_alongside_the_callback_id():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["json"] = json.loads(request.read().decode("utf-8"))
        return httpx.Response(200, json={"success": True})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        await client.answer_callback("cb-1", notification="Записали")
    finally:
        await client.client.aclose()

    assert captured["url"] == "https://platform-api.max.ru/answers?callback_id=cb-1"
    assert captured["json"] == {"notification": "Записали"}


@pytest.mark.asyncio
async def test_answer_callback_treats_success_false_as_an_error():
    """MAX отказывает не кодом, а телом: 200 и `success: false`."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": False, "message": "expired"})

    client = MaxClient(
        token="token",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://platform-api.max.ru",
        ),
    )

    try:
        with pytest.raises(MaxApiError, match="expired"):
            await client.answer_callback("cb-1", notification="Записали")
    finally:
        await client.client.aclose()
