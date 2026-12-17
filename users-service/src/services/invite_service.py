"""Одноразовые ссылки регистрации: токен, срок, ссылка на бота.

Знание о том, как выглядит токен и во что он разворачивается, собрано здесь: и
выдача (`/invites`), и погашение (`/internal/login/invite/redeem`) работают через
эти функции, чтобы формат ссылки нельзя было поменять в одном месте и забыть в другом.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta

import httpx

from src.config import Settings
from src.db.models import RegistrationInvite, now_utc

logger = logging.getLogger(__name__)

# 24 байта — 32 символа в base64url. Telegram принимает в `?start=` не больше 64
# символов из [A-Za-z0-9_-], а `token_urlsafe` ровно этим алфавитом и пользуется.
TOKEN_BYTES = 24
TOKEN_MAX_LENGTH = 64
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

# Сроки, которые предлагает интерфейс. Верхняя граница здесь общая для API: ссылка
# со сроком в год — это уже не «временная ссылка», а постоянный вход в профиль.
TTL_HOURS_CHOICES: tuple[int, ...] = (1, 24, 168)
TTL_HOURS_MIN = 1
TTL_HOURS_MAX = 720
DEFAULT_TTL_HOURS = 24

CHANNEL_LINK_TEMPLATES: dict[str, str] = {
    "telegram": "https://t.me/{username}?start={token}",
    "max": "https://max.ru/{username}?start={token}",
}


def new_token() -> str:
    """Новый токен ссылки. Показывается один раз — в ответе на выдачу."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> str:
    """SHA-256 токена: в базе лежит только он."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_well_formed(token: str) -> bool:
    """Похоже ли присланное на наш токен.

    Проверка до похода в базу: `/start` приносит любой текст, который человек
    дописал к команде, и искать его хеш среди выдач незачем.
    """
    return bool(_TOKEN_RE.match(token or ""))


def expires_at_for(ttl_hours: int | None, *, moment: datetime | None = None) -> datetime | None:
    """Срок действия ссылки. `None` — бессрочная (интерфейс такие не выдаёт)."""
    if ttl_hours is None:
        return None
    return (moment or now_utc()) + timedelta(hours=ttl_hours)


def bot_username(settings: Settings, channel: str) -> str:
    username = (
        settings.telegram_bot_username
        if channel == "telegram"
        else settings.max_bot_username
    )
    return username.strip().lstrip("@")


async def resolve_bot_usernames(
    settings: Settings, *, client: httpx.AsyncClient | None = None
) -> dict[str, str]:
    """Имена из env с дополнением из профилей авторизованных ботов.

    Явно заданная переменная окружения имеет приоритет. Если её нет, bot-service
    отдаёт имя, полученное при авторизации через MAX `GET /me` или Telegram
    `getMe`. Недоступность соседа не мешает выдать токен, но фиксируется в логах.
    """
    usernames = {
        channel: bot_username(settings, channel)
        for channel in CHANNEL_LINK_TEMPLATES
    }
    missing = [channel for channel, username in usernames.items() if not username]
    if not missing:
        return usernames

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=3.0)
    try:
        response = await http.get(
            f"{settings.bot_service_internal_url.rstrip('/')}/health"
        )
        response.raise_for_status()
        channels = response.json().get("channels") or {}
        for channel in missing:
            state = channels.get(channel) or {}
            username = str(state.get("bot_username") or "").strip().lstrip("@")
            if username:
                usernames[channel] = username
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        logger.warning("failed to resolve bot usernames from bot-service: %s", exc)
    finally:
        if owns_client:
            await http.aclose()
    return usernames


def deep_links(
    settings: Settings,
    token: str,
    *,
    usernames: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Ссылки на бота по каналам. Канал без настроенного имени бота опускается."""
    links: dict[str, str] = {}
    for channel, template in CHANNEL_LINK_TEMPLATES.items():
        username = str(
            usernames.get(channel, "")
            if usernames is not None
            else bot_username(settings, channel)
        ).strip().lstrip("@")
        if username:
            links[channel] = template.format(username=username, token=token)
    return links


def profile_kind(role_codes: list[str] | set[str]) -> str:
    """Студент или сотрудник — по тому же правилу, что и справочники людей.

    Нужно журналу выдач: он ведёт в карточку человека, а карточки у студента и
    сотрудника разные. Роль «Студент» остаётся у бывшего студента, которого позже
    сделали сотрудником, поэтому решает не она, а отсутствие служебных ролей.
    """
    return "student" if not (set(role_codes) - {"student"}) else "employee"


def serialize_invite(
    invite: RegistrationInvite,
    *,
    profile_name: str = "",
    profile_is_student: bool = False,
    creator_name: str = "",
    token: str = "",
    settings: Settings | None = None,
    bot_usernames: Mapping[str, str] | None = None,
) -> dict:
    """Строка журнала выдач.

    `token` и собранные из него ссылки попадают в ответ только сразу после выдачи:
    в базе токена нет, и в журнале это поле всегда пустое.
    """
    payload = {
        "id": invite.id,
        "profile_id": invite.profile_id,
        "profile_name": profile_name,
        "profile_is_student": profile_is_student,
        "created_by_id": invite.created_by_id,
        "created_by_name": creator_name,
        "status": invite.status(),
        "created_at": invite.created_at.isoformat() if invite.created_at else None,
        "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
        "used_at": invite.used_at.isoformat() if invite.used_at else None,
        "used_channel": invite.used_channel,
        "revoked_at": invite.revoked_at.isoformat() if invite.revoked_at else None,
    }
    if token and settings is not None:
        payload["token"] = token
        payload["links"] = deep_links(settings, token, usernames=bot_usernames)
    else:
        payload["token"] = ""
        payload["links"] = {}
    return payload
