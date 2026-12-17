"""Внутренний вызов ответа на нажатие кнопки.

`callback_id` приходит от мессенджера непрозрачным токеном, а уезжает в пути
внутреннего запроса — значит, за его экранирование отвечает клиент.
"""

import httpx
import pytest

from src.services.max_client import MaxClient


def _client(capture: list[httpx.Request]) -> MaxClient:
    def handler(request: httpx.Request) -> httpx.Response:
        capture.append(request)
        return httpx.Response(200, json={"status": "ok"})

    return MaxClient(
        "http://bot.local",
        "secret-token",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


@pytest.mark.asyncio
async def test_a_callback_id_with_url_characters_still_finds_its_route():
    calls: list[httpx.Request] = []
    client = _client(calls)

    await client.answer_callback("ab/cd+ef=", notification="Записали")

    assert (
        str(calls[0].url)
        == "http://bot.local/internal/max/callbacks/ab%2Fcd%2Bef%3D/answer"
    )
    await client.client.aclose()


@pytest.mark.asyncio
async def test_an_empty_callback_id_is_not_sent_anywhere():
    calls: list[httpx.Request] = []
    client = _client(calls)

    await client.answer_callback("", notification="Записали")

    assert calls == []
    await client.client.aclose()
