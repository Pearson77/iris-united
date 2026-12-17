from __future__ import annotations

import logging
from typing import Any

import httpx

from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.config import Settings

logger = logging.getLogger(__name__)

_MAX_INT64 = 2**63 - 1


class InternalRouter:

    def __init__(
        self,
        settings: Settings,
        channel: str = CHANNEL_MAX,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.channel = channel
        self.client = client or httpx.AsyncClient(
            timeout=settings.internal_http_timeout_seconds
        )
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.internal_service_token:
            headers["X-Internal-Token"] = self.settings.internal_service_token
        return headers

    def _body(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.channel == CHANNEL_MAX:
            return body
        return {**body, "channel": self.channel}

    async def _post(self, base_url: str, path: str, body: dict[str, Any]) -> None:
        try:
            response = await self.client.post(
                f"{base_url.rstrip('/')}{path}",
                json=self._body(body),
                headers=self._headers(),
            )
            if response.status_code >= 300:
                logger.warning(
                    "internal forward to %s%s returned %s: %s",
                    base_url,
                    path,
                    response.status_code,
                    response.text,
                )
        except httpx.HTTPError as exc:
            logger.warning("internal forward to %s%s failed: %s", base_url, path, exc)

    async def forward_callback(
        self,
        *,
        user_id: int,
        payload: str,
        callback_id: str | None,
        chat_id: str = "",
        actor_name: str = "",
        thread_id: int | None = None,
    ) -> None:
        """Передаёт подтверждённого автора, исходный чат и тему нажатия.

        Имя служит обращением; регистрацию проверяют по channel + user_id.
        """
        await self._post(
            self.settings.sender_service_internal_url,
            "/internal/callbacks",
            {
                "user_id": user_id,
                "payload": payload,
                "callback_id": callback_id,
                "chat_id": chat_id or None,
                "actor_name": actor_name[:255],
                "thread_id": thread_id,
            },
        )

    async def forward_bot_started(
        self, *, user: dict[str, Any], payload: str = ""
    ) -> None:
        """Передаёт начало диалога в сценарий регистрации.

        `payload` — то, что пришло в ссылке `?start=<токен>`: одноразовое
        приглашение на регистрацию. Поле отправляется всегда, даже пустым: старый
        sender-service лишнее поле игнорирует, а новый по нему и работает.
        """
        await self._post(
            self.settings.sender_service_internal_url,
            "/internal/bot-started",
            {"user": user, "payload": payload},
        )

    async def forward_bot_user(self, *, user: dict[str, Any]) -> None:
        """Передаёт данные пользователя бота в users-service."""
        user_id = user.get("user_id")
        if not isinstance(user_id, int):
            return

        names = {
            "first_name": str(user.get("first_name") or ""),
            "surname": str(user.get("last_name") or ""),
            "full_name": str(user.get("name") or ""),
        }

        key = (
            {"max_user_id": user_id}
            if self.channel == CHANNEL_MAX
            else {"user_id": user_id}
        )
        await self._post(
            self.settings.users_service_internal_url,
            "/internal/bot-users",
            {**key, **names},
        )

    async def forward_messenger_identity(self, *, user: dict[str, Any]) -> None:
        """Сохраняет публичное имя MAX отдельно от официального ФИО."""
        user_id = user.get("user_id")
        if (
            not isinstance(user_id, int)
            or isinstance(user_id, bool)
            or not 0 < user_id <= _MAX_INT64
        ):
            return
        first_name = str(user.get("first_name") or "").strip()
        last_name = str(user.get("last_name") or "").strip()
        display_name = str(user.get("name") or "").strip() or " ".join(
            part for part in (first_name, last_name) if part
        )
        await self._post(
            self.settings.users_service_internal_url,
            "/internal/messenger-identities",
            {
                "user_id": user_id,
                "first_name": first_name[:255],
                "last_name": last_name[:255],
                "display_name": display_name[:512],
                "username": str(user.get("username") or "").strip()[:255],
            },
        )

    async def forward_inbound_message(
        self, *, target: dict[str, Any], text: str, raw_message: dict[str, Any]
    ) -> None:
        """Передаёт входящее сообщение в sender-service."""
        await self._post(
            self.settings.sender_service_internal_url,
            "/internal/inbound-messages",
            {"target": target, "text": text, "message": raw_message},
        )

    async def forward_chat_event(
        self,
        *,
        event: str,
        chat_id: str,
        chat: dict[str, Any] | None = None,
        user: dict[str, Any] | None = None,
        title: str = "",
    ) -> None:
        """Передаёт событие беседы в sender-service — владельца сущности чата.

        `chat` заполняется, когда bot-service успел дотянуть полный объект беседы:
        иначе сосед узнал бы один только идентификатор и всё равно пошёл бы за
        деталями обратно сюда.
        """
        await self._post(
            self.settings.sender_service_internal_url,
            "/internal/chat-events",
            {
                "event": event,
                "chat_id": chat_id,
                "chat": chat,
                "user": user,
                "title": title,
            },
        )

    async def forward_bot_command(
        self, *, command: str, target: dict[str, Any]
    ) -> None:
        """Передаёт команду статистики в priem-service."""
        await self._post(
            self.settings.priem_service_internal_url,
            "/internal/bot-commands",
            {"command": command, "target": target},
        )

    async def forward_sender_command(
        self, *, command: str, target: dict[str, Any], user_id: int | None
    ) -> None:
        """Передаёт команду бота в sender-service.

        Туда уходят команды самого бота — регистрация, памятка, вызов администратора
        и отчёты по рассылкам; выгрузки приёмной кампании ведёт priem-service.
        """
        command_word = (command.split(maxsplit=1)[0] if command else "").split(
            "@", 1
        )[0].lower()
        # Старые версии sender-service трактовали любой запрос к /bot-commands
        # как административный /report. Общие пользовательские команды отправляем
        # на отдельный endpoint: при рассинхроне независимых деплоев старая версия
        # вернёт 404, но не раскроет пользователю отчёты по рассылкам.
        path = (
            "/internal/bot-commands"
            if command_word == "/report"
            else "/internal/user-bot-commands"
        )
        await self._post(
            self.settings.sender_service_internal_url,
            path,
            {"command": command, "target": target, "user_id": user_id},
        )


__all__ = ["CHANNEL_MAX", "CHANNEL_TELEGRAM", "InternalRouter"]
