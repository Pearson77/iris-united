"""Сообщает «Инициативному студенту» (proactive-students) об ответе на опрос.

Опрос за баллы — рассылка с `survey_points`: любое нажатие её кнопки-ответа
студентом приносит ему эти баллы. Начисляет и следит за «один раз на рассылку»
proactive-students, поэтому сообщать можно о каждом нажатии.
"""

from __future__ import annotations

import logging

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


class ProactiveClient:
    def __init__(
        self,
        base_url: str,
        internal_token: str,
        client: httpx.AsyncClient | None = None,
        timeout: float = 5.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.internal_token = internal_token
        self.client = client
        self.timeout = timeout

    @classmethod
    def from_settings(cls, settings: Settings) -> "ProactiveClient":
        return cls(
            settings.proactive_service_internal_url,
            settings.internal_service_token,
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    async def survey_answer_result(
        self, *, broadcast_id: int, profile_id: int, points: int, title: str
    ) -> dict:
        """Возвращает подтверждённый результат; временная ошибка допускает повтор."""
        if not self.configured:
            return {"status": "unavailable", "points": 0}
        http = self.client or httpx.AsyncClient(timeout=self.timeout)
        try:
            response = await http.post(
                f"{self.base_url}/internal/surveys/{broadcast_id}/answers",
                json={"profile_id": profile_id, "points": points, "title": title[:255]},
                headers={"X-Internal-Token": self.internal_token},
            )
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict) or result.get("status") not in {"awarded", "already_awarded", "not_found", "not_student", "no_semester"}:
                return {"status": "unavailable", "points": 0}
            return result
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "proactive-students survey answer failed: broadcast=%s profile=%s: %s",
                broadcast_id,
                profile_id,
                exc,
            )
            return {"status": "unavailable", "points": 0}
        finally:
            if self.client is None:
                await http.aclose()

    async def survey_answer(self, **kwargs) -> bool:
        """Compatibility API for callers which only need transport success."""
        result = await self.survey_answer_result(**kwargs)
        return result.get("status") != "unavailable"

    async def personal_initiative_history(self, profile_id: int, *, before_id: int | None = None, limit: int = 3) -> dict:
        if not self.configured:
            raise RuntimeError("initiative service unavailable")
        http = self.client or httpx.AsyncClient(timeout=self.timeout)
        params = {"limit": limit}
        if before_id is not None:
            params["before_id"] = before_id
        try:
            response = await http.get(
                f"{self.base_url}/internal/profiles/{profile_id}/initiative-history",
                params=params, headers={"X-Internal-Token": self.internal_token},
            )
            response.raise_for_status()
            result = response.json()
            if (not isinstance(result, dict) or result.get("profile_id") != profile_id
                    or isinstance(result.get("earned"), bool) or not isinstance(result.get("earned"), (int, float))
                    or not isinstance(result.get("items"), list)):
                raise ValueError("invalid initiative response")
            return result
        finally:
            if self.client is None:
                await http.aclose()
