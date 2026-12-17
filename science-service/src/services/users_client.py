"""Клиент внутреннего API users-service.

Профили и подразделения живут там; своя база science-service к ним не
подключена. Всё, что нужно о людях, берётся отсюда.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


class UsersServiceError(RuntimeError):
    """users-service недоступен: решения, зависящие от области, не принимаются."""


class UsersClient:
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
    ) -> "UsersClient":
        return cls(
            settings.users_service_url,
            settings.internal_service_token,
            client=client,
            timeout=settings.upstream_timeout_seconds,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        return headers

    async def get_authorization_context(self, profile_id: int) -> dict[str, Any]:
        """Актуальные права и подразделения профиля.

        При ошибке связи -- пустой контекст: запрет безопаснее разрешения
        (область `unit` без подразделений пуста, а не глобальна).
        """
        empty: dict[str, Any] = {
            "profile_id": profile_id,
            "found": False,
            "is_active": False,
            "full_name": "",
            "permissions": [],
            "subdivision_ids": [],
        }
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/profiles/{profile_id}/authorization",
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.warning("users-service authorization fetch failed for profile=%s: %s", profile_id, exc)
            return empty
        if response.status_code >= 300:
            logger.warning(
                "users-service /internal/profiles/%s/authorization returned %s",
                profile_id,
                response.status_code,
            )
            return empty
        try:
            return response.json()
        except ValueError:
            return empty

    async def list_staff(
        self,
        *,
        subdivision_ids: list[int] | None = None,
        profile_ids: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Справочник сотрудников: ФИО и подразделения.

        Падает `UsersServiceError`, а не возвращает пустоту: пустой ответ здесь
        неотличим от «в подразделении никого нет», и закрытая проверка требует
        явного отказа.
        """
        body: dict[str, Any] = {}
        if subdivision_ids is not None:
            body["subdivision_ids"] = sorted(subdivision_ids)
        if profile_ids is not None:
            body["profile_ids"] = sorted(profile_ids)
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/staff",
                headers=self._headers(),
                json=body,
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(f"users-service /internal/profiles/staff is unreachable: {exc}") from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service /internal/profiles/staff returned {response.status_code}"
            )
        try:
            return list(response.json().get("items", []))
        except ValueError as exc:
            raise UsersServiceError("users-service /internal/profiles/staff returned invalid JSON") from exc
