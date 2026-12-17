"""Клиент внутреннего API proactive-students: баллы за участие в мероприятиях.

Сюда уходит состав проведённого мероприятия; сколько баллов кому положено,
решает proactive-students. Вызов идемпотентен — повтор ничего не удваивает.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


class ProactiveClient:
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
    ) -> "ProactiveClient":
        return cls(
            settings.proactive_service_url,
            settings.internal_service_token,
            client=client,
            timeout=settings.upstream_timeout_seconds,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def sync_event(self, event_id: int, payload: dict[str, Any]) -> bool:
        """Отправляет состав; False — не дошло. Не бросает: баллы — побочный
        эффект, работа с мероприятием от них не зависит."""
        headers = {"Content-Type": "application/json"}
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        try:
            response = await self.client.put(
                f"{self.base_url}/internal/events/{event_id}/participants",
                json=payload,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            logger.warning("proactive-students is unreachable for event=%s: %s", event_id, exc)
            return False
        if response.status_code >= 300:
            logger.warning(
                "proactive-students event %s participants returned %s",
                event_id,
                response.status_code,
            )
            return False
        return True
