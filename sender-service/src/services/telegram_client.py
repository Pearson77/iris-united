from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from src.config import Settings
from src.services.messenger_http import post_message

logger = logging.getLogger(__name__)


class TelegramApiError(RuntimeError):
    pass


class TelegramClient:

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
    ) -> "TelegramClient":
        return cls(
            settings.telegram_service_internal_url,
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
            raise TelegramApiError(
                f"bot-service {path} returned {response.status_code}: {response.text}"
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
            "/internal/telegram/messages",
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
        return await self.send_message(
            target, text, attachments=attachments, keyboard=keyboard
        )

    async def send_with_file(
        self,
        target: dict[str, Any],
        text: str,
        *,
        attachment_type: str,
        filename: str,
        content: bytes,
        content_type: str | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        data = {
            "target": json.dumps(target),
            "text": text,
            "attachment_type": attachment_type,
        }
        if keyboard is not None:
            data["keyboard"] = json.dumps(keyboard)
        response = await post_message(self.client,
            f"{self.base_url}/internal/telegram/messages/with-file",
            data=data,
            files={
                "file": (filename, content, content_type or "application/octet-stream")
            },
            headers=self._headers(json_body=False),
        )
        if response.status_code >= 300:
            raise TelegramApiError(
                f"bot-service send_with_file returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def edit_message(
        self,
        message_id: str | int,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
        *,
        chat_id: int | str | None = None,
    ) -> dict[str, Any]:
        if chat_id is None:
            raise TelegramApiError("chat_id is required to edit a Telegram message")
        response = await self.client.put(
            f"{self.base_url}/internal/telegram/messages/{message_id}",
            params={"chat_id": str(chat_id)},
            json={"text": text, "attachments": attachments, "keyboard": keyboard},
            headers=self._headers(),
        )
        if response.status_code >= 300:
            raise TelegramApiError(
                f"bot-service edit_message returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def delete_message(
        self, message_id: str | int, *, chat_id: int | str | None = None
    ) -> dict[str, Any]:
        if chat_id is None:
            raise TelegramApiError("chat_id is required to delete a Telegram message")
        response = await self.client.delete(
            f"{self.base_url}/internal/telegram/messages/{message_id}",
            params={"chat_id": str(chat_id)},
            headers=self._headers(json_body=False),
        )
        if response.status_code >= 300:
            raise TelegramApiError(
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
        await self._post(
            f"/internal/telegram/callbacks/{callback_id}/answer",
            {"notification": notification, "message": message},
        )
