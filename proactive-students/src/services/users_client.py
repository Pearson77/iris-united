"""Клиент внутреннего API users-service.

Профили живут там, и свою базу proactive-students к ним не подключает: ФИО и
группа студента берутся отсюда и ложатся снимком рядом с баллами.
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

    async def scope_info(
        self, profile_ids: list[int], *, strict: bool = False
    ) -> dict[int, dict[str, Any]]:
        """ФИО, группа и вид (студент/сотрудник) профилей пачкой.

        По умолчанию не падает: без ответа соседа снимок останется пустым, а
        баллы всё равно начислятся по id. `strict` — когда по ответу решают,
        существует ли человек: тогда сбой связи — ошибка, а не «не найден».
        """
        requested = sorted({int(pid) for pid in profile_ids if int(pid) > 0})
        if not requested:
            return {}
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/scope-info",
                json={"profile_ids": requested},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.warning("users-service scope-info failed: %s", exc)
            if strict:
                raise UsersServiceError(f"users-service не ответил: {exc}") from exc
            return {}
        if response.status_code >= 300:
            logger.warning("users-service scope-info returned %s", response.status_code)
            if strict:
                raise UsersServiceError(f"users-service вернул {response.status_code}")
            return {}
        try:
            items = response.json().get("items", [])
        except ValueError:
            return {}
        return {int(item["profile_id"]): item for item in items if item.get("profile_id")}

    async def find_people(self, full_name: str, group_title: str = "") -> dict[str, Any]:
        """Ищет профиль по ФИО (и группе) тем же сопоставлением, что и списки
        участников мероприятий. Ответ — строка сопоставления с кандидатами."""
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/match-participants",
                json={"items": [{"full_name": full_name, "group_title": group_title}]},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(f"users-service не ответил: {exc}") from exc
        if response.status_code >= 300:
            raise UsersServiceError(f"users-service вернул {response.status_code}")
        items = response.json().get("items", [])
        return items[0] if items else {"match_status": "not_found", "candidates": []}
