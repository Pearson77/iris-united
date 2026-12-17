from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from src.config import Settings
from src.channels.max.html_chunks import split_html

logger = logging.getLogger(__name__)


def split_text(text: str, max_length: int = 3000) -> list[str]:
    """Делит текст на фрагменты допустимого размера."""
    if len(text) <= max_length:
        return [text]
    if '<' in text or '&' in text:
        return split_html(text,max_length)
    chunks: list[str] = []
    remaining = text
    while remaining:
        chunks.append(remaining[:max_length])
        remaining = remaining[max_length:]
    return chunks


class MaxApiError(RuntimeError):
    """Ошибка внешнего API MAX.

    `status_code` нужен вызывающим, которым важно отличить «беседы нет» от «MAX
    недоступен»: 404 по чату — это состояние сущности, а не сбой интеграции.
    """

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class MaxClient:

    def __init__(
        self,
        token: str,
        base_url: str = "https://platform-api.max.ru",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": token}
        self.client = client or httpx.AsyncClient(timeout=60)
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "MaxClient":
        return cls(settings.max_bot_token, settings.max_api_base, client=client)

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Выполняет запрос к внешнему API."""
        waited = 0.0
        for attempt in range(4):
            try:
                response = await self.client.request(
                    method,
                    f"{self.base_url}{path}",
                    params={k: v for k, v in (params or {}).items() if v not in (None, "")},
                    json=json_body,
                    headers=self.headers,
                    timeout=20,
                )
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                if attempt == 3:
                    raise
                await asyncio.sleep(2 ** attempt)
                continue
            if response.status_code != 429 or attempt == 3:
                break
            try:
                delay = max(1.0, float(response.headers.get("Retry-After", 2 ** attempt)))
            except (ValueError, TypeError):
                delay = float(2 ** attempt)
            if not 0 < delay <= 60 or waited + delay > 60:
                break
            waited += delay
            logger.warning("MAX rate limit; retrying the current operation in %ss", delay)
            await asyncio.sleep(delay)
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {"raw": response.text}
        if response.status_code < 200 or response.status_code >= 300:
            exc = MaxApiError(
                f"MAX API {response.status_code}: {data}", response.status_code
            )
            logger.error("MAX API error: %s", exc)
            raise exc
        return data

    @staticmethod
    def _build_message_body(
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"text": text, "format": "html", "notify": True}
        if attachments:
            body["attachments"] = list(attachments)
        if keyboard:
            body.setdefault("attachments", [])
            if (
                isinstance(keyboard, list)
                and keyboard
                and isinstance(keyboard[0], dict)
                and keyboard[0].get("type") == "inline_keyboard"
            ):
                body["attachments"].extend(keyboard)
            else:
                body["attachments"].append(
                    {"type": "inline_keyboard", "payload": {"buttons": keyboard}}
                )
        return body

    async def send_message(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if target.get("chat_id"):
            params["chat_id"] = target["chat_id"]
        elif target.get("user_id"):
            params["user_id"] = target["user_id"]
        if not params:
            raise ValueError("No user_id or chat_id for message target")
        body = self._build_message_body(
            text, attachments=attachments, keyboard=keyboard
        )
        return await self.request("POST", "/messages", params=params, json_body=body)

    async def send_long_message(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        responses: list[dict[str, Any]] = []
        for index, chunk in enumerate(split_text(text, 3000)):
            responses.append(
                await self.send_message(
                    target,
                    chunk,
                    attachments if index == 0 else None,
                    keyboard if index == 0 else None,
                )
            )
        return responses

    async def create_upload_url(self, upload_type: str) -> dict[str, Any]:
        return await self.request("POST", "/uploads", params={"type": upload_type})

    @staticmethod
    def _attachment_token(result: dict[str, Any]) -> str | None:
        token = result.get("token")
        if token:
            return str(token)

        photos = result.get("photos")
        if isinstance(photos, dict):
            for value in photos.values():
                if isinstance(value, dict) and value.get("token"):
                    return str(value["token"])
        return None

    async def upload_media(
        self,
        upload_type: str,
        *,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ) -> dict[str, Any]:
        upload_info = await self.create_upload_url(upload_type)
        upload_url = upload_info["url"]
        files = {
            "data": (filename, content, content_type or "application/octet-stream")
        }
        response = await self.client.post(upload_url, files=files, timeout=60)
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {"raw": response.text}
        if response.status_code < 200 or response.status_code >= 300:
            exc = MaxApiError(
                f"MAX upload {response.status_code}: {data}", response.status_code
            )
            logger.error("MAX upload error: %s", exc)
            raise exc
        merged = (
            {**upload_info, **data} if isinstance(data, dict) else dict(upload_info)
        )
        token = self._attachment_token(merged)
        if token:
            merged["token"] = token
        else:
            merged.pop("token", None)
        return merged

    async def send_with_attachment_retry(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[list[dict[str, Any]]] | None = None,
        retries: int = 3,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        responses = []
        for index, chunk in enumerate(split_text(text, 3000)):
            responses.append(await self._send_attachment_chunk(
                target, chunk, attachments=attachments if index == 0 else None,
                keyboard=keyboard if index == 0 else None, retries=retries))
        return responses[0] if len(responses) == 1 else responses

    async def _send_attachment_chunk(
        self, target, text, *, attachments=None, keyboard=None, retries=3,
    ) -> dict[str, Any]:
        delay = 1.0
        for attempt in range(retries):
            try:
                return await self.send_message(
                    target, text, attachments=attachments, keyboard=keyboard
                )
            except MaxApiError as exc:
                message = str(exc)
                if "attachment.not.ready" not in message or attempt == retries - 1:
                    raise
                await asyncio.sleep(delay)
                delay *= 2
        return {}

    async def edit_message(
        self,
        message_id: str,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        body = self._build_message_body(
            text, attachments=attachments, keyboard=keyboard
        )
        return await self.request(
            "PUT", "/messages", params={"message_id": message_id}, json_body=body
        )

    async def delete_message(self, message_id: str) -> dict[str, Any]:
        return await self.request(
            "DELETE", "/messages", params={"message_id": message_id}
        )

    async def answer_callback(
        self,
        callback_id: str | None,
        notification: str | None = None,
        message: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not callback_id:
            return {}
        body: dict[str, Any] = {}
        if message:
            body["message"] = message
        if notification is not None:
            body["notification"] = notification
        if not body:
            body["notification"] = ""
        result = await self.request(
            "POST", "/answers", params={"callback_id": callback_id}, json_body=body
        )
        # `/answers` сообщает об отказе не кодом, а телом ответа: 200 и
        # `success: false`. Без этой проверки непоказанное пользователю окно
        # выглядело бы как успешный ответ, и разбираться было бы не с чем.
        if isinstance(result, dict) and result.get("success") is False:
            raise MaxApiError(
                f"MAX API /answers refused the callback answer: "
                f"{result.get('message') or result}",
                200,
            )
        return result if isinstance(result, dict) else {}

    async def edit_my_info(
        self,
        *,
        name: str | None = None,
        description: str | None = None,
        commands: list[dict[str, Any]] | None = None,
        photo: dict[str, Any] | None = None,
        include_photo: bool = False,
    ) -> dict[str, Any]:
        """PATCH /me меняет только явно переданные поля профиля бота."""
        body: dict[str, Any] = {
            key: value
            for key, value in {
                "name": name,
                "description": description,
                "commands": commands,
            }.items()
            if value is not None
        }
        # Для удаления MAX требует именно JSON null, поэтому одного `photo is not None`
        # недостаточно, чтобы отличить удаление от отсутствующего поля.
        if include_photo:
            body["photo"] = photo
        return await self.request("PATCH", "/me", json_body=body)

    async def set_my_commands(self, commands: list[dict[str, Any]]) -> dict[str, Any]:
        """Полностью заменяет меню команд по запросу внутреннего API."""
        # MAX удаляет старые команды пустым списком. Сброс перед
        # записью также сбрасывает возможную устаревшую привязку пункта `/help`.
        cleared = await self.request(
            "PATCH", "/me/commands", json_body={"commands": []}
        )
        if not commands:
            return cleared
        return await self.request(
            "PATCH", "/me/commands", json_body={"commands": commands}
        )

    async def set_my_profile(
        self, *, name: str, description: str
    ) -> dict[str, Any]:
        return await self.edit_my_info(name=name, description=description)

    async def set_my_profile_photo(
        self, content: bytes, *, filename: str, content_type: str
    ) -> dict[str, Any]:
        uploaded = await self.upload_media(
            "image",
            filename=filename,
            content=content,
            content_type=content_type,
        )
        if isinstance(uploaded.get("photos"), dict):
            photo = {"photos": uploaded["photos"]}
        elif uploaded.get("token"):
            photo = {"token": str(uploaded["token"])}
        else:
            raise MaxApiError("MAX не вернул токен загруженного аватара")
        return await self.edit_my_info(photo=photo, include_photo=True)

    async def remove_my_profile_photo(self) -> dict[str, Any]:
        return await self.edit_my_info(photo=None, include_photo=True)

    async def get_me(self) -> dict[str, Any]:
        """GET /me — профиль бота. Используется health-эндпоинтом, чтобы страница «MAX-бот»
        показывала, под каким аккаунтом сервис авторизован (как и у Telegram)."""
        return await self.request("GET", "/me")

    async def list_chats(
        self, *, count: int = 50, marker: int | None = None
    ) -> dict[str, Any]:
        """GET /chats — беседы, в которых состоит бот, одной страницей.

        `marker` из ответа указывает на следующую страницу; обход целиком делает
        `iter_chats`, чтобы вызывающему не приходилось помнить про пагинацию.
        """
        return await self.request(
            "GET", "/chats", params={"count": count, "marker": marker}
        )

    async def iter_chats(self, *, page_size: int = 50) -> list[dict[str, Any]]:
        """Полный список бесед бота: обходит страницы, пока MAX отдаёт marker."""
        chats: list[dict[str, Any]] = []
        marker: int | None = None
        seen_markers: set[int] = set()
        while True:
            page = await self.list_chats(count=page_size, marker=marker)
            items = page.get("chats") or []
            chats.extend(item for item in items if isinstance(item, dict))
            marker = page.get("marker")
            # Пустая страница и повтор marker'а — обе ситуации означают конец
            # выдачи. Проверка на повтор защищает от бесконечного цикла, если MAX
            # вернёт тот же marker вместо null.
            if not items or marker in (None, "") or marker in seen_markers:
                return chats
            seen_markers.add(marker)

    async def get_chat(self, chat_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/chats/{chat_id}")

    async def get_chat_membership(self, chat_id: str) -> dict[str, Any]:
        """GET /chats/{id}/members/me — членство самого бота в беседе."""
        return await self.request("GET", f"/chats/{chat_id}/members/me")

    async def leave_chat(self, chat_id: str) -> dict[str, Any]:
        return await self.request("DELETE", f"/chats/{chat_id}/members/me")

    async def register_webhook(
        self, url: str, secret: str, update_types: list[str] | None = None
    ) -> dict[str, Any]:
        """POST /subscriptions — подписка на вебхук.

        Повторный вызов с тем же URL MAX трактует как обновление подписки, так что
        перерегистрация из админки не требует предварительного удаления.
        """
        body: dict[str, Any] = {"url": url}
        if update_types:
            body["update_types"] = list(update_types)
        if secret:
            body["secret"] = secret
        return await self.request("POST", "/subscriptions", json_body=body)

    async def list_webhooks(self) -> dict[str, Any]:
        return await self.request("GET", "/subscriptions")

    async def delete_webhook(self, url: str) -> dict[str, Any]:
        return await self.request("DELETE", "/subscriptions", params={"url": url})
