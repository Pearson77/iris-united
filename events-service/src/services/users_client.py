"""Клиент внутреннего API users-service.

Профили, учебные группы и кафедры живут там, и свою базу events-service к ним
не подключает. Всё, что нужно про людей, берётся отсюда.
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
                headers=self._headers(), timeout=3.0,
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
            payload=response.json()
            return payload if isinstance(payload,dict)else empty
        except ValueError:
            return empty

    async def list_subdivisions(self) -> list[dict[str, Any]]:
        """Плоский справочник кафедр для импорта плана и фильтров отчётов."""
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/subdivisions", headers=self._headers()
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(
                f"users-service /internal/subdivisions is unreachable: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service /internal/subdivisions returned {response.status_code}"
            )
        payload = response.json()
        items = payload.get("items", payload) if isinstance(payload, dict) else payload
        return list(items or [])

    async def match_participants(
        self, items: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Сопоставляет строки «ФИО + группа» с профилями студентов.

        Пачкой, а не по человеку на строку: в списке участников их до сотни, и
        сотня HTTP-запросов превратила бы загрузку файла в минуту ожидания.
        """
        if not items:
            return []
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/match-participants",
                json={"items": items},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(
                f"users-service /internal/profiles/match-participants is unreachable: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                "users-service /internal/profiles/match-participants returned "
                f"{response.status_code}"
            )
        payload = response.json()
        return list(payload.get("items", []))

    async def match_historical_identities(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Internal literal identity mode; never supplies a historical group."""
        if not items:
            return []
        if len(items)>2000:
            raise UsersServiceError('Historical identity request exceeds2000')
        try:
            response=await self.client.post(f'{self.base_url}/internal/profiles/match-participants',
                json={'items':items,'historical_identity_only':True},headers=self._headers())
        except httpx.HTTPError as exc:
            raise UsersServiceError('Historical identity service is unreachable')from exc
        if response.status_code>=300:
            raise UsersServiceError(f'Historical identity service returned {response.status_code}')
        payload=response.json()
        if not isinstance(payload,dict)or payload.get('historical_identity_mode')!='literal-active-student-profile-v1':
            raise UsersServiceError('Historical identity capability is unavailable')
        return list(payload.get('items')or[])

    async def match_staff(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Сопоставляет ФИО ответственных с профилями сотрудников.

        Строка -- `{"full_name", "subdivision_id", "key"}`; ответ приходит с
        тем же `key`. Сопоставление только точное: найденный профиль получает
        право вести мероприятие.
        """
        if not items:
            return []
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/match-staff",
                json={"items": items},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(
                f"users-service /internal/profiles/match-staff is unreachable: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service /internal/profiles/match-staff returned {response.status_code}"
            )
        payload = response.json()
        return list(payload.get("items", []))

    async def scope_profiles(self, profile_ids: list[int]) -> list[dict]:
        if not profile_ids:
            return []
        try:
            response=await self.client.post(f'{self.base_url}/internal/profiles/scope-info',
                json={'profile_ids':profile_ids},headers=self._headers())
            response.raise_for_status()
            return response.json().get('items',[])
        except httpx.HTTPError as exc:
            raise UsersServiceError('Не удалось получить профили участников') from exc

    async def profile_names(self, profile_ids: list[int]) -> dict[int, str]:
        """ФИО по идентификаторам профилей; не ответил сервис -- пустой словарь.

        В журнал действий пишется логин (`X-User-Name`), а в истории
        мероприятия человеку нужно ФИО.
        """
        wanted = sorted({pid for pid in profile_ids if pid and pid > 0})
        if not wanted:
            return {}
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/scope-info",
                json={"profile_ids": wanted},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.warning("users-service scope-info is unreachable: %s", exc)
            return {}
        if response.status_code >= 300:
            logger.warning("users-service scope-info returned %s", response.status_code)
            return {}
        names: dict[int, str] = {}
        for item in response.json().get("items", []):
            if item.get("profile_id") and item.get("full_name"):
                names[int(item["profile_id"])] = str(item["full_name"])
        return names

    async def department_people(self, subdivision_ids: list[int]) -> dict:
        try:
            response = await self.client.post(f"{self.base_url}/internal/events/department-people",
                headers=self._headers(), json={"subdivision_ids": subdivision_ids})
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise UsersServiceError("Не удалось получить ответственных кафедр") from exc


    async def event_student_directory(self, action: str, **filters) -> dict:
        try:
            response = await self.client.post(f"{self.base_url}/internal/events/student-directory",
                headers=self._headers(), json={"action": action, "allowed_department_ids": [], **filters})
            response.raise_for_status()
            value = response.json()
            if not isinstance(value, dict):
                raise ValueError("invalid directory")
            return value
        except (httpx.HTTPError, ValueError) as exc:
            raise UsersServiceError("Справочник студентов временно недоступен") from exc

    async def event_group_context(self, group_ids: list[int]) -> dict:
        try:
            response = await self.client.post(f"{self.base_url}/internal/events/group-context",
                headers=self._headers(), json={"group_ids": group_ids})
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise UsersServiceError("Не удалось получить подтверждённые группы и кураторов") from exc

    async def event_group_departments(self, group_ids: list[int]) -> list[dict]:
        """Recorded groups, including historical/empty ones; no student records."""
        result = []
        ids = sorted(set(group_ids))
        for offset in range(0, len(ids), 200):
            try:
                response = await self.client.post(f"{self.base_url}/internal/study-groups/lookup",
                    headers=self._headers(), json={"ids": ids[offset:offset + 200]})
                response.raise_for_status()
                result.extend(response.json()["items"])
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                raise UsersServiceError("Не удалось получить кафедры учебных групп") from exc
        return result
