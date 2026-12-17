from __future__ import annotations

import logging
import time
from typing import Any

from src.services.channels import CHANNEL_MAX
import contextlib

logger = logging.getLogger(__name__)


DEFAULT_TTL_SECONDS = 600


PENDING_TTL_SECONDS = 600


# Опрос поступивших длиннее любого разумного «окна регистрации»: между вопросами
# человек уходит и возвращается через час, а то и назавтра. Поэтому у его состояния
# свой срок, а не общий десятиминутный.
SURVEY_TTL_SECONDS = 7 * 24 * 3600


# Стадия разговора о регистрации: что именно бот ждёт следующим сообщением. Без неё
# ввод учебной группы перехватывался бы поиском по ФИО -- флаг ожидания один на весь
# разговор и о шагах внутри него ничего не знает.
STAGE_NAME = "name"
STAGE_GROUP = "group"


# Черновик заявки: подтверждённое ФИО и ввод группы. Час, а не общие десять минут --
# человек уходит смотреть номер своей группы в расписании или спрашивает у соседа.
# Заявки в этот момент ещё нет, и потерянное состояние возвращает его к вводу ФИО.
CLAIM_TTL_SECONDS = 3600


DEFAULT_ATTEMPT_LIMIT = 20
DEFAULT_ATTEMPT_WINDOW_SECONDS = 3600


class LoginStateStore:

    def __init__(
        self,
        redis_client: Any | None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        *,
        attempt_limit: int = DEFAULT_ATTEMPT_LIMIT,
        attempt_window_seconds: int = DEFAULT_ATTEMPT_WINDOW_SECONDS,
    ) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._attempt_limit = attempt_limit
        self._attempt_window = attempt_window_seconds

        self._memory: dict[str, tuple[float, Any]] = {}

    @classmethod
    async def create(
        cls,
        redis_url: str,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        *,
        attempt_limit: int = DEFAULT_ATTEMPT_LIMIT,
        attempt_window_seconds: int = DEFAULT_ATTEMPT_WINDOW_SECONDS,
    ) -> "LoginStateStore":
        kwargs = {
            "attempt_limit": attempt_limit,
            "attempt_window_seconds": attempt_window_seconds,
        }
        try:
            from redis.asyncio import from_url as redis_from_url

            client = redis_from_url(redis_url, encoding="utf-8", decode_responses=True)
            await client.ping()
            return cls(client, ttl_seconds, **kwargs)
        except Exception:
            logger.warning(
                "LoginStateStore: Redis unavailable, using in-process fallback"
            )
            return cls(None, ttl_seconds, **kwargs)

    @property
    def attempt_limit(self) -> int:
        """Возвращает допустимое число попыток входа."""
        return self._attempt_limit

    @staticmethod
    def _key(channel: str, user_id: int) -> str:
        return f"login:await:{channel}:{user_id}"

    @staticmethod
    def _pending_key(channel: str, user_id: int) -> str:
        return f"login:pending:{channel}:{user_id}"

    @staticmethod
    def _attempts_key(channel: str, user_id: int) -> str:
        return f"login:attempts:{channel}:{user_id}"

    @staticmethod
    def _role_key(channel: str, user_id: int) -> str:
        return f"login:role:{channel}:{user_id}"

    @staticmethod
    def _stage_key(channel: str, user_id: int) -> str:
        return f"login:stage:{channel}:{user_id}"

    @staticmethod
    def _claim_key(channel: str, user_id: int) -> str:
        return f"login:claim:{channel}:{user_id}"

    @staticmethod
    def _group_query_key(channel: str, user_id: int) -> str:
        return f"login:groupq:{channel}:{user_id}"

    @staticmethod
    def _group_pending_key(channel: str, user_id: int) -> str:
        return f"login:grouppick:{channel}:{user_id}"

    @staticmethod
    def _survey_key(channel: str, user_id: int) -> str:
        return f"survey:question:{channel}:{user_id}"

    @staticmethod
    def _survey_choice_key(channel: str, user_id: int, question_id: str) -> str:
        return f"survey:choice:{channel}:{user_id}:{question_id}"

    #

    def _memory_get(self, key: str) -> Any | None:
        entry = self._memory.get(key)
        if entry is None:
            return None
        expires_at, value = entry

        if expires_at <= time.monotonic():
            self._memory.pop(key, None)
            return None
        return value

    def _memory_set(self, key: str, value: str, ttl: int) -> None:
        self._memory[key] = (time.monotonic() + ttl, value)

    async def _set(self, key: str, value: str, ttl: int) -> None:
        if self._redis is not None:
            try:
                await self._redis.set(key, value, ex=ttl)
                return
            except Exception:
                logger.warning(
                    "LoginStateStore: Redis SET failed, falling back to memory",
                    exc_info=True,
                )
        self._memory_set(key, value, ttl)

    async def _get(self, key: str) -> str | None:
        if self._redis is not None:
            try:
                return await self._redis.get(key)
            except Exception:
                logger.warning(
                    "LoginStateStore: Redis GET failed, falling back to memory",
                    exc_info=True,
                )
        return self._memory_get(key)

    async def _delete(self, key: str) -> None:
        if self._redis is not None:
            try:
                await self._redis.delete(key)
                return
            except Exception:
                logger.warning(
                    "LoginStateStore: Redis DEL failed, falling back to memory",
                    exc_info=True,
                )
        self._memory.pop(key, None)

    async def set_awaiting(
        self, user_id: int, channel: str = CHANNEL_MAX, *, ttl: int | None = None
    ) -> None:
        """Отмечает, что бот ждёт от человека сообщения.

        `ttl` задаётся на шаге учебной группы: там ожидание живёт столько же, сколько
        черновик заявки, иначе флаг погаснет раньше собранных данных.
        """
        await self._set(self._key(channel, int(user_id)), "1", ttl or self._ttl)

    async def is_awaiting(self, user_id: int, channel: str = CHANNEL_MAX) -> bool:
        return await self._get(self._key(channel, int(user_id))) is not None

    async def clear(self, user_id: int, channel: str = CHANNEL_MAX) -> None:
        await self._delete(self._key(channel, int(user_id)))
        await self._delete(self._role_key(channel, int(user_id)))
        await self.clear_claim(int(user_id), channel)
        await self.clear_pending(int(user_id), channel)

    # -- выбранная в приветствии роль ---------------------------------------------------

    async def set_role(
        self, user_id: int, role: str, channel: str = CHANNEL_MAX
    ) -> None:
        """Запоминает, какую кнопку человек нажал: «Куратор» или «Студент»."""
        await self._set(self._role_key(channel, int(user_id)), role, self._ttl)

    async def get_role(self, user_id: int, channel: str = CHANNEL_MAX) -> str | None:
        raw = await self._get(self._role_key(channel, int(user_id)))
        return str(raw) if raw else None

    # -- заявка на регистрацию ----------------------------------------------------------
    #
    # Всё, что человек назвал до создания заявки, живёт здесь: в payload кнопки ФИО и
    # название группы не влезают -- у Telegram на `callback_data` 64 байта.

    async def clear_claim(self, user_id: int, channel: str = CHANNEL_MAX) -> None:
        """Забывает черновик заявки, не трогая выбранную роль.

        Нужно на «Исправить»: человек возвращается к вводу ФИО, а роль он уже назвал.
        Оставить прежнее подтверждённое ФИО нельзя -- следующая заявка ушла бы
        администратору не на того.
        """
        await self._delete(self._stage_key(channel, int(user_id)))
        await self._delete(self._claim_key(channel, int(user_id)))
        await self._delete(self._group_query_key(channel, int(user_id)))
        await self.clear_group_pending(int(user_id), channel)

    async def set_stage(
        self, user_id: int, stage: str, channel: str = CHANNEL_MAX
    ) -> None:
        """Запоминает, чего бот ждёт: ФИО или учебной группы."""
        ttl = CLAIM_TTL_SECONDS if stage == STAGE_GROUP else self._ttl
        await self._set(self._stage_key(channel, int(user_id)), stage, ttl)

    async def get_stage(self, user_id: int, channel: str = CHANNEL_MAX) -> str:
        """Текущая стадия; по умолчанию -- ввод ФИО, с него начинается регистрация."""
        raw = await self._get(self._stage_key(channel, int(user_id)))
        return str(raw) if raw else STAGE_NAME

    async def set_claim(
        self, user_id: int, full_name: str, channel: str = CHANNEL_MAX
    ) -> None:
        """Хранит ФИО, которое человек подтвердил, не найдясь в базе."""
        await self._set(
            self._claim_key(channel, int(user_id)), full_name, CLAIM_TTL_SECONDS
        )

    async def get_claim(self, user_id: int, channel: str = CHANNEL_MAX) -> str:
        raw = await self._get(self._claim_key(channel, int(user_id)))
        return str(raw) if raw else ""

    async def set_group_query(
        self, user_id: int, text: str, channel: str = CHANNEL_MAX
    ) -> None:
        """Хранит ввод группы как есть: он уйдёт в заявку даже без совпадения."""
        await self._set(
            self._group_query_key(channel, int(user_id)), text, CLAIM_TTL_SECONDS
        )

    async def get_group_query(self, user_id: int, channel: str = CHANNEL_MAX) -> str:
        raw = await self._get(self._group_query_key(channel, int(user_id)))
        return str(raw) if raw else ""

    async def set_group_pending(
        self, user_id: int, group_ids: list[int], channel: str = CHANNEL_MAX
    ) -> None:
        """Запоминает предложенные группы -- как `set_pending` для профилей."""
        key = self._group_pending_key(channel, int(user_id))
        unique_ids = list(dict.fromkeys(int(gid) for gid in group_ids))
        if not unique_ids:
            await self._delete(key)
            return
        await self._set(
            key, ",".join(str(gid) for gid in unique_ids), CLAIM_TTL_SECONDS
        )

    async def is_group_pending(
        self, user_id: int, group_id: int, channel: str = CHANNEL_MAX
    ) -> bool:
        raw = await self._get(self._group_pending_key(channel, int(user_id)))
        if not raw:
            return False
        return str(int(group_id)) in {part for part in str(raw).split(",") if part}

    async def clear_group_pending(
        self, user_id: int, channel: str = CHANNEL_MAX
    ) -> None:
        await self._delete(self._group_pending_key(channel, int(user_id)))

    # -- опрос поступивших --------------------------------------------------------------

    async def set_survey_question(
        self, user_id: int, question_id: str, channel: str = CHANNEL_MAX
    ) -> None:
        await self._set(
            self._survey_key(channel, int(user_id)), question_id, SURVEY_TTL_SECONDS
        )

    async def get_survey_question(
        self, user_id: int, channel: str = CHANNEL_MAX
    ) -> str | None:
        raw = await self._get(self._survey_key(channel, int(user_id)))
        return str(raw) if raw else None

    async def clear_survey(self, user_id: int, channel: str = CHANNEL_MAX) -> None:
        await self._delete(self._survey_key(channel, int(user_id)))

    async def set_survey_choice(
        self,
        user_id: int,
        question_id: str,
        option_ids: list[str],
        channel: str = CHANNEL_MAX,
    ) -> None:
        """Хранит отмеченные галочки, пока человек не нажал «Готово».

        Черновик выбора живёт только здесь: писать в базу на каждое нажатие значило
        бы считать ответом каждую промежуточную комбинацию.
        """
        key = self._survey_choice_key(channel, int(user_id), question_id)
        if not option_ids:
            await self._delete(key)
            return
        await self._set(key, ",".join(option_ids), SURVEY_TTL_SECONDS)

    async def get_survey_choice(
        self, user_id: int, question_id: str, channel: str = CHANNEL_MAX
    ) -> list[str]:
        raw = await self._get(
            self._survey_choice_key(channel, int(user_id), question_id)
        )
        if not raw:
            return []
        return [part for part in str(raw).split(",") if part]

    async def clear_survey_choice(
        self, user_id: int, question_id: str, channel: str = CHANNEL_MAX
    ) -> None:
        await self._delete(
            self._survey_choice_key(channel, int(user_id), question_id)
        )

    async def set_pending(
        self, user_id: int, profile_ids: list[int], channel: str = CHANNEL_MAX
    ) -> None:
        key = self._pending_key(channel, int(user_id))
        unique_ids = list(dict.fromkeys(int(pid) for pid in profile_ids))
        if not unique_ids:
            await self._delete(key)
            return
        await self._set(
            key, ",".join(str(pid) for pid in unique_ids), PENDING_TTL_SECONDS
        )

    async def is_pending(
        self, user_id: int, profile_id: int, channel: str = CHANNEL_MAX
    ) -> bool:
        raw = await self._get(self._pending_key(channel, int(user_id)))
        if not raw:
            return False
        return str(int(profile_id)) in {part for part in str(raw).split(",") if part}

    async def clear_pending(self, user_id: int, channel: str = CHANNEL_MAX) -> None:
        await self._delete(self._pending_key(channel, int(user_id)))

    # -- rate limit --------------------------------------------------------------------

    async def register_attempt(self, user_id: int, channel: str = CHANNEL_MAX) -> int:
        key = self._attempts_key(channel, int(user_id))
        raw = await self._get(key)
        try:
            used = int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            used = 0
        if used == 0:
            await self._set(key, "1", self._attempt_window)
            return 1
        used += 1
        ttl = await self._ttl_left(key)
        await self._set(key, str(used), ttl)
        return used

    async def _ttl_left(self, key: str) -> int:
        if self._redis is not None:
            try:
                ttl = await self._redis.ttl(key)
                if isinstance(ttl, int) and ttl > 0:
                    return ttl
            except Exception:
                logger.warning("LoginStateStore: Redis TTL failed", exc_info=True)
        entry = self._memory.get(key)
        if entry is not None:
            left = int(entry[0] - time.monotonic())
            if left > 0:
                return left
        return self._attempt_window

    async def is_rate_limited(self, user_id: int, channel: str = CHANNEL_MAX) -> bool:
        raw = await self._get(self._attempts_key(channel, int(user_id)))
        try:
            return int(raw) >= self._attempt_limit if raw is not None else False
        except (TypeError, ValueError):
            return False

    async def reset_attempts(self, user_id: int, channel: str = CHANNEL_MAX) -> None:
        await self._delete(self._attempts_key(channel, int(user_id)))

    async def close(self) -> None:
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.aclose()
