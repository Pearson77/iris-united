"""Клиент внутреннего API users-service.

Профили живут там, и свою базу requests-service к ним не подключает: ФИО
автора и рассматривающего берётся отсюда.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


class UsersServiceError(RuntimeError):
    pass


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
        """Актуальные права и связи профиля.

        При любой ошибке связи возвращает пустой контекст, а не падает: запрет
        безопаснее разрешения, а сам запрос при этом получит 403, а не 500.
        """
        empty: dict[str, Any] = {
            "profile_id": profile_id,
            "found": False,
            "is_active": False,
            "permissions": [],
            "subdivision_ids": [],
            "curated_group_ids": [],
        }
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/profiles/{profile_id}/authorization",
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "users-service authorization fetch failed for profile=%s: %s",
                profile_id,
                exc,
            )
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
