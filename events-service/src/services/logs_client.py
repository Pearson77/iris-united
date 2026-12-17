"""Клиент внутреннего API logs-service.

Журнал действий живёт там: events-service пишет в него через RabbitMQ и читает
историю своего мероприятия отсюда. Права на журнал у logs-service свои
(`audit.actions.view.global`), а историю мероприятия должен видеть каждый, кто
видит мероприятие, -- поэтому читает её сервис, проверив доступ сам.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)

SERVICE_NAME = "events"
ENTITY_EVENT = "event"


class LogsServiceError(RuntimeError):
    pass


class LogsClient:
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
    ) -> "LogsClient":
        return cls(
            settings.logs_service_url,
            settings.internal_service_token,
            client=client,
            timeout=settings.upstream_timeout_seconds,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def event_history(self, event_id: int, limit: int = 200) -> list[dict[str, Any]]:
        """Записи журнала о мероприятии, новые сверху."""
        headers = {"X-Internal-Token": self.internal_token} if self.internal_token else {}
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/action-logs/entity",
                params={
                    "service": SERVICE_NAME,
                    "entity_type": ENTITY_EVENT,
                    "entity_id": event_id,
                    "limit": limit,
                },
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise LogsServiceError(f"logs-service is unreachable: {exc}") from exc
        if response.status_code >= 300:
            raise LogsServiceError(
                f"logs-service /internal/action-logs/entity returned {response.status_code}"
            )
        return list(response.json().get("items", []))
