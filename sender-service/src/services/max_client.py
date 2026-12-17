from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from src.config import Settings
from src.services.messenger_http import post_message

logger = logging.getLogger(__name__)


class MaxApiError(RuntimeError):
    pass


class MaxClient:

    def __init__(
        self,
        base_url: str,
        internal_token: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.internal_token = internal_token
        self.client = client or httpx.AsyncClient(timeout=60)
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "MaxClient":
        return cls(
            settings.bot_service_internal_url,
            settings.internal_service_token,
            client=client,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _headers(self, *, json_body: bool = True) -> dict[str, str]:
        headers = {}
        if json_body:
            headers["Content-Type"] = "application/json"
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        return headers

    async def _post(self, path: str, json_body: dict[str, Any]) -> dict[str, Any]:
        response = await post_message(self.client,
            f"{self.base_url}{path}", json=json_body, headers=self._headers()
        )
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service {path} returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def _get(self, path: str) -> dict[str, Any]:
        try:
            response = await self.client.get(
                f"{self.base_url}{path}", headers=self._headers(json_body=False)
            )
        except httpx.RequestError as exc:
            raise MaxApiError(f"bot-service {path}: {type(exc).__name__}") from exc
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service {path} returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def list_chats(self) -> list[dict[str, Any]]:
        """Беседы, в которых состоит бот, в контракте bot-service."""
        result = await self._get("/internal/max/chats")
        return list(result.get("items") or [])

    async def get_chat(self, max_chat_id: str) -> dict[str, Any]:
        """Одна беседа.

        `status` в ответе -- `ok` либо `not_found`: пропавшая беседа не ошибка
        интеграции, а состояние, которое надо записать себе.
        """
        return await self._get(f"/internal/max/chats/{max_chat_id}")

    async def leave_chat(self, max_chat_id: str) -> dict[str, Any]:
        response = await self.client.delete(
            f"{self.base_url}/internal/max/chats/{max_chat_id}/membership",
            headers=self._headers(json_body=False),
        )
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service chat leave returned {response.status_code}: "
                f"{response.text}"
            )
        return response.json()

    async def send_message(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        result = await self._post(
            "/internal/max/messages",
            {
                "target": target,
                "text": text,
                "attachments": attachments,
                "keyboard": keyboard,
            },
        )
        return result.get("responses", [])

    async def send_with_attachment_retry(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        result = await self._post(
            "/internal/max/messages",
            {
                "target": target,
                "text": text,
                "attachments": attachments,
                "keyboard": keyboard,
                "retry_on_attachment_not_ready": True,
            },
        )
        return result.get("responses", [])

    async def edit_message(
        self,
        message_id: str | int,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        response = await self.client.put(
            f"{self.base_url}/internal/max/messages/{message_id}",
            json={"text": text, "attachments": attachments, "keyboard": keyboard},
            headers=self._headers(),
        )
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service edit_message returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def delete_message(self, message_id: str | int) -> dict[str, Any]:
        response = await self.client.delete(
            f"{self.base_url}/internal/max/messages/{message_id}",
            headers=self._headers(json_body=False),
        )
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service delete_message returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def answer_callback(
        self,
        callback_id: str | None,
        notification: str | None = None,
        message: dict[str, Any] | None = None,
    ) -> None:
        if not callback_id:
            return
        # `callback_id` — непрозрачный токен мессенджера: в нём законно встречаются
        # символы, которые в пути значат другое (`/`, `?`, `#`). Без экранирования
        # такой ответ просто не нашёл бы свой маршрут в bot-service.
        await self._post(
            f"/internal/max/callbacks/{quote(callback_id, safe='')}/answer",
            {"notification": notification, "message": message},
        )

    async def upload_media(
        self,
        upload_type: str,
        *,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ) -> dict[str, Any]:
        headers = self._headers(json_body=False)
        response = await self.client.post(
            f"{self.base_url}/internal/max/uploads",
            params={"upload_type": upload_type},
            files={
                "file": (filename, content, content_type or "application/octet-stream")
            },
            headers=headers,
        )
        if response.status_code >= 300:
            raise MaxApiError(
                f"bot-service upload_media returned {response.status_code}: {response.text}"
            )
        return response.json()
