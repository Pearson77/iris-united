from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM

logger = logging.getLogger(__name__)


# Кем человек назвался кнопкой в приветствии бота: «Куратор» ищет среди сотрудников
# (включая кураторов-студентов), «Студент» — среди поступивших.
AUDIENCE_STAFF = "staff"
AUDIENCE_STUDENT = "student"


class UsersServiceError(RuntimeError):
    pass


class UsersClient:

    def __init__(
        self,
        base_url: str,
        internal_token: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.internal_token = internal_token
        self.client = client or httpx.AsyncClient(timeout=60)
        self._owns_client = client is None
        self._survey_questions: list[dict[str, Any]] | None = None

    @classmethod
    def from_settings(
        cls, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> "UsersClient":
        return cls(
            settings.users_service_internal_url,
            settings.internal_service_token,
            client=client,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.internal_token:
            headers["X-Internal-Token"] = self.internal_token
        return headers

    async def personal_academic_statistics(self, user_id: int, *, channel: str) -> dict[str, Any]:
        response = await self.client.get(
            f"{self.base_url}/internal/academic-statistics",
            params={"channel": channel, "user_id": user_id},
            headers=self._headers(), timeout=3.0,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("registered"), bool):
            raise UsersServiceError("Некорректный ответ личной статистики")
        if result["registered"] and (
            isinstance(result.get("profile_id"), bool) or not isinstance(result.get("profile_id"), int)
            or not isinstance(result.get("items"), list) or not isinstance(result.get("methodology"), dict)
        ):
            raise UsersServiceError("Некорректный ответ личной статистики")
        return result

    async def get_authorization_context(self, profile_id: int) -> dict[str, Any]:
        """Загружает актуальные права и связи профиля с запретом при ошибке связи."""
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
            return response.json()
        except ValueError:
            return empty

    async def resolve_audience(
        self,
        items: list[dict[str, Any]],
        actor_id: int | None = None,
        *,
        system_context: bool = False,
        students_only: bool = False,
    ) -> dict[str, Any]:
        body = {"items": items, "actor_id": actor_id, "system_context": system_context}
        if students_only:
            body["students_only"] = True
        response = await self.client.post(
            f"{self.base_url}/internal/audience/resolve",
            json=body,
            headers=self._headers(),
        )
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service /internal/audience/resolve returned {response.status_code}: {response.text}"
            )
        return response.json()

    async def broadcast_delivery_eligibility(self, targets, actor_id=None, *, system_context=False):
        response = await self.client.post(
            f"{self.base_url}/internal/broadcast/delivery-eligibility", headers=self._headers(),
            json={"targets": targets, "actor_id": actor_id, "system_context": system_context})
        if response.status_code == 403:
            return [{"allowed": False, "reason": "Право на рассылку отозвано"} for _ in targets]
        if response.status_code >= 300:
            raise UsersServiceError("Проверка разрешения рассылки временно недоступна")
        try:
            payload = response.json()
            rows = payload["results"]
            valid = payload.get("authorized") is True and isinstance(rows, list) and len(rows) == len(targets)
            valid = valid and all(isinstance(r, dict) and isinstance(r.get("allowed"), bool) and isinstance(r.get("reason"), str) for r in rows)
            if not valid:
                raise ValueError
            return rows
        except (ValueError, KeyError, TypeError) as exc:
            raise UsersServiceError("Некорректный ответ проверки рассылки") from exc

    async def resolve_mailing_catalog(self, actor_id):
        response = await self.client.post(f"{self.base_url}/internal/email/routing-catalog",
            headers=self._headers(), json={"actor_id": actor_id})
        if response.status_code == 403:
            raise PermissionError("Нет права отправлять с почтового ящика")
        if response.status_code >= 300:
            raise UsersServiceError("Проверка каталога рассылок временно недоступна")
        try:
            payload = response.json()
            if payload.get("authorized") is not True or not isinstance(payload.get("aliases"), list):
                raise ValueError
            return payload
        except (ValueError, TypeError, AttributeError) as exc:
            raise UsersServiceError("Некорректный ответ каталога рассылок") from exc

    async def resolve_email_audience(self, items: list[dict[str, Any]], actor_id: int) -> dict[str, Any]:
        # Unlike optional lookups, a dependency failure is never an empty list
        # of email addresses. The independent worker records/retries the error.
        response = await self.client.post(
            f"{self.base_url}/internal/email/audience", headers=self._headers(),
            json={"items": items, "actor_id": actor_id, "system_context": False},
        )
        if response.status_code == 403:
            raise PermissionError("Нет права на почтовую отправку или адресат вне области доступа")
        if response.status_code >= 300:
            raise UsersServiceError("Сервис почтовой аудитории временно недоступен")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UsersServiceError("Некорректный ответ сервиса почтовой аудитории") from exc
        if not isinstance(payload, dict) or payload.get("authorized") is not True or not isinstance(payload.get("recipients"), list):
            raise UsersServiceError("Некорректный ответ сервиса почтовой аудитории")
        return payload

    async def resolve_group_email_audience(self, group_ids: list[int], actor_id: int) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.base_url}/internal/email/groups", headers=self._headers(),
            json={"group_ids": group_ids, "actor_id": actor_id},
        )
        if response.status_code == 403:
            raise PermissionError("Нет права на почтовую отправку или группа вне области доступа")
        if response.status_code >= 300:
            raise UsersServiceError("Сервис почтовых адресов групп временно недоступен")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UsersServiceError("Некорректный ответ сервиса почтовых адресов групп") from exc
        if not isinstance(payload, dict) or payload.get("authorized") is not True or not isinstance(payload.get("groups"), list):
            raise UsersServiceError("Некорректный ответ сервиса почтовых адресов групп")
        return payload

    async def resolve_selected_group_email_audience(self, items: list[dict[str, Any]], actor_id: int) -> dict[str, Any]:
        response = await self.client.post(
            f"{self.base_url}/internal/email/selected-groups", headers=self._headers(),
            json={"items": items, "actor_id": actor_id, "system_context": False},
        )
        if response.status_code == 403:
            raise PermissionError("Нет права на почтовую отправку или группа вне области доступа")
        if response.status_code >= 300:
            raise UsersServiceError("Сервис почтовых адресов групп временно недоступен")
        try:
            payload = response.json()
        except ValueError as exc:
            raise UsersServiceError("Некорректный ответ сервиса почтовых адресов групп") from exc
        if not isinstance(payload, dict) or payload.get("authorized") is not True or not isinstance(payload.get("groups"), list):
            raise UsersServiceError("Некорректный ответ сервиса почтовых адресов групп")
        return payload

    async def audience_scope_violations(
        self, items: list[dict[str, Any]], actor_id: int | None = None
    ) -> list[str]:
        """Возвращает выбранные объекты аудитории вне зоны доступа автора.

        Пустой список — выбор допустим. Область считает users-service: только он
        знает, чья группа на какой кафедре и кого куратор ведёт.
        """
        body = {"items": items, "actor_id": actor_id, "system_context": False}
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/audience/validate",
                json=body,
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(
                f"users-service /internal/audience/validate request failed: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service /internal/audience/validate returned "
                f"{response.status_code}: {response.text}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise UsersServiceError(
                "users-service /internal/audience/validate returned a non-JSON body"
            ) from exc
        return [str(value) for value in payload.get("rejected", [])]

    async def _login_post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self.client.post(
                f"{self.base_url}{path}", json=body, headers=self._headers()
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(
                f"users-service {path} request failed: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service {path} returned {response.status_code}: {response.text}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise UsersServiceError(
                f"users-service {path} returned a non-JSON body"
            ) from exc

    async def login_search(
        self,
        full_name: str,
        *,
        channel: str = CHANNEL_MAX,
        audience: str = AUDIENCE_STAFF,
    ) -> list[dict[str, Any]]:
        payload = await self._login_post(
            "/internal/login/search",
            {"full_name": full_name, "channel": channel, "audience": audience},
        )
        return list(payload.get("candidates", []))

    async def login_get_candidate(
        self,
        profile_id: int,
        *,
        channel: str = CHANNEL_MAX,
        audience: str = AUDIENCE_STAFF,
    ) -> dict[str, Any] | None:
        payload = await self._login_post(
            "/internal/login/candidate",
            {"profile_id": profile_id, "channel": channel, "audience": audience},
        )
        return payload.get("candidate")

    async def login_bind(
        self,
        profile_id: int,
        user_id: int,
        *,
        channel: str = CHANNEL_MAX,
        audience: str = AUDIENCE_STAFF,
    ) -> dict[str, Any]:
        """Привязывает аккаунт мессенджера к профилю.

        Возвращает ответ целиком, а не только `status`: при успехе users-service
        отдаёт в `profile` имя-отчество и ссылку на личную папку — из них бот
        собирает приветствие зарегистрировавшемуся.

        `audience` — та самая кнопка из приветствия: она решает, профиль какого вида
        человеку вообще разрешено занять.
        """
        return await self._login_post(
            "/internal/login/bind",
            {
                "profile_id": profile_id,
                "channel": channel,
                "user_id": user_id,
                "audience": audience,
            },
        )

    async def login_redeem_invite(
        self, token: str, user_id: int, *, channel: str = CHANNEL_MAX
    ) -> dict[str, Any]:
        """Гасит одноразовую ссылку регистрации и привязывает к профилю аккаунт.

        Профиль назван в самом токене, поэтому ни ФИО, ни выбранной кнопки-роли
        здесь нет: users-service сам решает, кого привязывать и можно ли.
        """
        return await self._login_post(
            "/internal/login/invite/redeem",
            {"token": token, "channel": channel, "user_id": user_id},
        )

    # -- опрос поступивших --------------------------------------------------------------
    #
    # Вопросы и ответы живут в users-service: бот отвечает за разговор, но не за то,
    # о чём спрашивают, и не за то, где ответы потом показывать.

    async def survey_questions(self) -> list[dict[str, Any]]:
        """Каталог вопросов. Кэшируется на процесс: он меняется только с релизом."""
        if self._survey_questions is None:
            try:
                response = await self.client.get(
                    f"{self.base_url}/internal/survey/questions",
                    headers=self._headers(),
                )
            except httpx.HTTPError as exc:
                raise UsersServiceError(
                    f"users-service /internal/survey/questions failed: {exc}"
                ) from exc
            if response.status_code >= 300:
                raise UsersServiceError(
                    "users-service /internal/survey/questions returned "
                    f"{response.status_code}"
                )
            self._survey_questions = list(response.json().get("items", []))
        return self._survey_questions

    async def survey_state(self, profile_id: int, *, channel: str | None = None,
                           user_id: int | None = None) -> dict[str, Any]:
        return await self._login_post(
            "/internal/survey/state", {"profile_id": profile_id,
                **self._survey_actor(channel, user_id)}
        )

    @staticmethod
    def _survey_actor(channel: str | None, user_id: int | None) -> dict[str, Any]:
        if channel is None and user_id is None:
            return {}
        if channel not in {CHANNEL_MAX, CHANNEL_TELEGRAM} or isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise UsersServiceError("Trusted messenger identity required")
        return {"channel": channel, "user_id": user_id}

    async def survey_answer(
        self,
        profile_id: int,
        question_id: str,
        *,
        option_ids: list[str] | None = None,
        text: str = "",
        skipped: bool = False,
        channel: str | None = None,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        return await self._login_post(
            "/internal/survey/answer",
            {
                "profile_id": profile_id,
                "question_id": question_id,
                "option_ids": option_ids or [],
                "text": text,
                "skipped": skipped,
                **self._survey_actor(channel, user_id),
            },
        )

    async def get_profile_by_messenger(
        self, user_id: int, *, channel: str = CHANNEL_MAX, strict: bool = False
    ) -> dict[str, Any] | None:
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/by-messenger",
                json={"channel": channel, "user_id": user_id},
                headers=self._headers(),
            )
            if response.status_code >= 300:
                logger.warning(
                    "users-service /internal/profiles/by-messenger returned %s",
                    response.status_code,
                )
                if strict:
                    raise UsersServiceError("Регистрация временно недоступна")
                return None
            packet = response.json()
            if not isinstance(packet, dict) or "profile" not in packet:
                raise ValueError("Invalid messenger lookup response")
            return packet.get("profile")
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "users-service messenger lookup failed for %s/%s: %s",
                channel,
                user_id,
                exc,
            )
            if strict:
                raise UsersServiceError("Регистрация временно недоступна") from exc
            return None

    async def get_profiles_scope_info(
        self, profile_ids: list[int]
    ) -> dict[int, dict[str, Any]]:
        """Возвращает снимок принадлежности профилей для скоупа диалогов.

        Ошибка связи не роняет запись сообщения: диалог просто останется со старым
        снимком, и его обновит следующая попытка.
        """
        requested = sorted({pid for pid in profile_ids if pid})
        if not requested:
            return {}
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/profiles/scope-info",
                json={"profile_ids": requested},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.warning("users-service scope-info request failed: %s", exc)
            return {}
        if response.status_code >= 300:
            logger.warning(
                "users-service /internal/profiles/scope-info returned %s",
                response.status_code,
            )
            return {}
        try:
            payload = response.json()
        except ValueError:
            return {}
        items = payload.get("items") or []
        return {
            int(item["profile_id"]): item
            for item in items
            if isinstance(item, dict) and item.get("profile_id") is not None
        }

    async def get_profile_role_levels(
        self, profile_ids: list[int]
    ) -> dict[int, int]:
        """Ранги ролей авторов рассылок — по ним отсекаются рассылки дирекции.

        Недоступность users-service здесь не ошибка списка: пустой словарь даёт
        ранг 0, то есть «обычный автор», и список остаётся тем, каким был до
        появления правила. Прятать чужие рассылки из-за сетевого сбоя было бы
        хуже, чем показать их лишний раз.
        """
        snapshot = await self.get_profiles_scope_info(profile_ids)
        levels: dict[int, int] = {}
        for profile_id, item in snapshot.items():
            value = item.get("role_level")
            if isinstance(value, int):
                levels[profile_id] = value
        return levels

    async def get_study_groups(
        self, group_ids: list[int], *, actor_id: int | None = None
    ) -> dict[int, dict[str, Any]]:
        """Названия учебных групп по идентификаторам.

        Привязка чата к группе — связь по значению, поэтому существование группы
        проверяется здесь же: несуществующего идентификатора в ответе не будет.
        В отличие от снимка диалогов, недоступность users-service тут возвращает
        пустой словарь, а вызывающий решает, ошибка это или просто устаревшее
        название.

        `actor_id` — автор рассылки, которой нужен контекст группы. Без него
        поимённый состав группы в ответ не попадает: `{group_students}` доступен
        тому, кому открыты сами учебные группы (куратору-преподавателю в том
        числе), и решает это users-service.
        """
        requested = sorted({int(gid) for gid in group_ids if gid})
        if not requested:
            return {}
        try:
            response = await self.client.post(
                f"{self.base_url}/internal/study-groups/lookup",
                json={"ids": requested, "actor_id": actor_id},
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.warning("users-service study-groups lookup failed: %s", exc)
            return {}
        if response.status_code >= 300:
            logger.warning(
                "users-service /internal/study-groups/lookup returned %s",
                response.status_code,
            )
            return {}
        try:
            payload = response.json()
        except ValueError:
            return {}
        return {
            int(item["id"]): item
            for item in payload.get("items") or []
            if isinstance(item, dict) and item.get("id") is not None
        }

    # -- заявки на регистрацию ----------------------------------------------------------

    async def search_study_groups(
        self, query: str, *, limit: int = 5
    ) -> dict[str, Any]:
        """Подбирает учебную группу по тому, что человек написал боту.

        Недоступность users-service или отсутствие маршрута (старая версия во время
        выката) ошибкой разговора не считается: бот примет введённое как есть, а
        группу уточнит администратор. Тупика для собеседника это не создаёт, поэтому
        и падать здесь нечему.
        """
        try:
            payload = await self._login_post(
                "/internal/study-groups/search",
                {"query": query, "limit": limit},
            )
        except UsersServiceError:
            logger.warning("study group search failed", exc_info=True)
            return {"items": [], "truncated": False}
        return {
            "items": list(payload.get("items") or []),
            "truncated": bool(payload.get("truncated")),
        }

    async def registration_approve(self, body: dict[str, Any]) -> dict[str, Any]:
        """Заводит студента по одобренной заявке или привязывает его к профилю.

        Ошибку намеренно не глушим, в отличие от подбора группы: одобрение не должно
        тихо считаться выполненным, иначе заявка закроется, а профиля не будет.
        """
        return await self._login_post("/internal/registration/approve", body)

    async def get_author_context(self, profile_id: int) -> dict[str, Any]:
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/profiles/{profile_id}/context",
                headers=self._headers(),
            )
            if response.status_code >= 300:
                return {}
            return response.json()
        except httpx.HTTPError as exc:
            logger.warning(
                "users-service author-context fetch failed for profile=%s: %s",
                profile_id,
                exc,
            )
            return {}

    async def get_profile_messenger_ids(self, profile_id: int) -> dict[str, int | None]:
        try:
            response = await self.client.get(
                f"{self.base_url}/internal/profiles/{profile_id}/context",
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            raise UsersServiceError(
                f"users-service /internal/profiles/{profile_id}/context request failed: {exc}"
            ) from exc
        if response.status_code >= 300:
            raise UsersServiceError(
                f"users-service /internal/profiles/{profile_id}/context returned {response.status_code}: {response.text}"
            )
        payload = response.json()

        def _as_int(value: Any) -> int | None:
            return int(value) if value is not None else None

        return {
            CHANNEL_MAX: _as_int(payload.get("max_user_id")),
            CHANNEL_TELEGRAM: _as_int(payload.get("telegram_user_id")),
        }

    async def get_profile_max_user_id(self, profile_id: int) -> int | None:
        return (await self.get_profile_messenger_ids(profile_id))[CHANNEL_MAX]


    async def profile_export_details(self, profile_ids, actor_id):
        response=await self.client.post(f"{self.base_url}/internal/profiles/export-details",json={"profile_ids":profile_ids,"actor_id":actor_id},headers=self._headers())
        response.raise_for_status()
        return {int(p["id"]):p for p in response.json().get("items",[])}

    async def birthday_candidates(self, on, profile_id: int | None = None):
        """Fail closed; only users-service decides active educational eligibility."""
        path = "/internal/birthdays/candidates"
        if profile_id is not None:
            path += f"/{int(profile_id)}"
        response = await self.client.get(f"{self.base_url}{path}",
            params={"on": on.isoformat()}, headers=self._headers())
        if response.status_code == 404 and profile_id is not None:
            return []
        if response.status_code >= 300:
            raise UsersServiceError("Проверка дней рождения временно недоступна")
        try:
            payload = response.json()
            rows = payload["items"]
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError
            return rows
        except (ValueError, KeyError, TypeError) as exc:
            raise UsersServiceError("Некорректный ответ проверки дней рождения") from exc


async def current_dialog_scope_info(client,profile_ids):
    """Dialog-only canonical enrollment proof; raw users API stays unchanged."""
    ids=sorted({pid for pid in profile_ids if type(pid)is int and pid>0})
    info={}
    for start in range(0,len(ids),250):
        info.update(await client.get_profiles_scope_info(ids[start:start+250]))
    targets=sorted({item['canonical_profile_id']for pid,item in info.items()
        if pid in ids and isinstance(item,dict)and type(item.get('canonical_profile_id'))is int
        and item['canonical_profile_id']>0 and item['canonical_profile_id']!=pid})
    canonical={}
    for start in range(0,len(targets),250):
        canonical.update(await client.get_profiles_scope_info(targets[start:start+250]))
    output={}
    for pid in ids:
        physical=info.get(pid)
        if not isinstance(physical,dict):continue
        target=physical.get('canonical_profile_id')
        if type(target)is not int or target<=0:continue
        current=physical if target==pid else canonical.get(target)
        if (not isinstance(current,dict)or type(current.get('profile_id'))is not int
                or current['profile_id']!=target or current.get('canonical_profile_id')!=target
                or current.get('is_active')is not True):continue
        output[pid]={**current,'profile_id':pid,'canonical_profile_id':target}
    return output
