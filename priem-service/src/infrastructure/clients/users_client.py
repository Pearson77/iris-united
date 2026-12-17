from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import httpx

from config import get_settings

logger = logging.getLogger(__name__)


class UsersApiError(RuntimeError):
    pass


class UsersClient:
    """Синхронный клиент внутренних маршрутов users-service.

    Приёмная кампания не хранит людей: получатели отчётов задаются ролями
    системы, а какие профили в этих ролях и какой у них MAX-идентификатор —
    знает users-service. Клиент синхронный, потому что и рассылка отчётов, и
    фоновые задачи TaskIQ здесь синхронные.
    """

    def __init__(
        self, base_url: str | None = None, internal_token: str | None = None
    ) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.users_service_internal_url).rstrip("/")
        self._internal_token = (
            internal_token
            if internal_token is not None
            else settings.internal_service_token
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._internal_token:
            headers["X-Internal-Token"] = self._internal_token
        return headers

    def _request(
        self, method: str, path: str, *, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=20) as client:
                response = client.request(
                    method,
                    f"{self._base_url}{path}",
                    json=json,
                    headers=self._headers(),
                )
        except httpx.HTTPError as exc:
            raise UsersApiError(f"users-service {path} request failed: {exc}") from exc
        if response.status_code >= 300:
            raise UsersApiError(
                f"users-service {path} returned {response.status_code}: {response.text}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UsersApiError(
                f"users-service {path} returned a non-JSON body"
            ) from exc
        return payload if isinstance(payload, dict) else {"items": payload}

    def list_roles(self) -> list[dict[str, object]]:
        """Возвращает каталог ролей системы для выбора получателей отчётов."""
        payload = self._request("GET", "/internal/roles")
        items = payload.get("items")
        return list(items) if isinstance(items, list) else []

    def max_user_ids_for_roles(self, role_ids: Sequence[int]) -> list[str]:
        """Возвращает MAX-идентификаторы профилей указанных ролей.

        Роли разворачиваются тем же маршрутом, что и аудитория рассылок, но с
        системным контекстом: у планового отчёта нет автора-пользователя, чьей
        областью видимости его следовало бы ограничивать.
        """
        wanted = [int(role_id) for role_id in role_ids]
        if not wanted:
            return []
        payload = self._request(
            "POST",
            "/internal/audience/resolve",
            json={
                "items": [{"type": "role", "ids": wanted}],
                "actor_id": None,
                "system_context": True,
            },
        )
        recipients = payload.get("recipients")
        if not isinstance(recipients, list):
            return []
        user_ids: list[str] = []
        for recipient in recipients:
            if not isinstance(recipient, dict):
                continue
            max_user_id = recipient.get("max_user_id")
            # Профиль без привязки к MAX получателем быть не может.
            if max_user_id in (None, ""):
                continue
            value = str(max_user_id)
            if value not in user_ids:
                user_ids.append(value)
        return user_ids
