"""Клиент внутреннего API proactive-students: резерв баллов под заявку на приз.

Баллы, каталог и остатки живут там; отсюда уходит только «в каком состоянии
должны быть баллы по заявке № N». Вызов идемпотентен, поэтому его можно
повторять при каждой смене статуса.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)

STATE_HELD = "held"
STATE_COMMITTED = "committed"
STATE_RELEASED = "released"


class ProactiveServiceError(RuntimeError):
    """proactive-students не ответил — решение по баллам принять нельзя."""


class ReservationRefused(RuntimeError):
    """Отказ по существу (не хватает баллов, приз закончился). Текст — для человека."""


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

    async def reserve(
        self,
        *,
        request_id: int,
        profile_id: int,
        prize_id: int,
        quantity: int,
        state: str,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        try:
            response = await self.client.put(
                f"{self.base_url}/internal/reservations/{request_id}",
                json={
                    "profile_id": profile_id,
                    "prize_id": prize_id,
                    "quantity": quantity,
                    "state": state,
                },
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise ProactiveServiceError(f"сервис баллов не ответил: {exc}") from exc
        if response.status_code == 409:
            try:
                detail = str(response.json().get("detail") or "")
            except ValueError:
                detail = ""
            raise ReservationRefused(detail or "Обмен сейчас невозможен")
        if response.status_code >= 300:
            logger.warning(
                "proactive-students reservation %s returned %s",
                request_id,
                response.status_code,
            )
            raise ProactiveServiceError(f"сервис баллов вернул {response.status_code}")
        return response.json()
