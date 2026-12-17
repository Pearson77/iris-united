"""Клиент внутреннего API sender-service: личные уведомления автору заявки.

В какой мессенджер писать — MAX или Telegram — решает sender-service: он знает,
что у человека привязано. Отсюда уходит только id профиля и текст.
"""

from __future__ import annotations

import logging

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


class SenderClient:
    def __init__(
        self,
        base_url: str,
        internal_token: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.internal_token = internal_token
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self._owns_client = client is None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "SenderClient":
        return cls(
            settings.sender_service_url,
            settings.internal_service_token,
            client=client,
            timeout=settings.upstream_timeout_seconds,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def notify(self, profile_id: int, text: str) -> bool:
        """Пишет человеку; True — сообщение дошло хотя бы в один мессенджер.

        Не бросает исключений: заявка к этому моменту уже сохранена, и
        недоставленное уведомление не должно превращать её подачу в ошибку.
        """
        headers = {"Content-Type": "application/json"}
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/notifications/personal",
                json={"profile_id": profile_id, "text": text},
                headers=headers,
            )
        except httpx.HTTPError as exc:
            logger.warning("sender-service is unreachable: %s", exc)
            return False
        if response.status_code >= 300:
            logger.warning(
                "sender-service /internal/notifications/personal returned %s",
                response.status_code,
            )
            return False
        try:
            return bool(response.json().get("delivered"))
        except ValueError:
            return False
