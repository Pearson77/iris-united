from __future__ import annotations

import ipaddress
import secrets
from collections.abc import AsyncGenerator, Awaitable, Callable

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings, get_settings
from src.core.database import Database
from src.permissions.catalog import (
    PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL,
    PERM_ROLES_VIEW_GLOBAL,
)
from src.services.auth_service import AuthService, VerifiedIdentity
from src.services.files_client import FilesClient
from src.services.policy import AuthorizationContext, load_context

ACCESS_COOKIE = "users_access_token"
REFRESH_COOKIE = "users_refresh_token"


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_files_client(request: Request) -> FilesClient:
    return request.app.state.files_client


async def get_db_session(
    database: Database = Depends(get_database),
) -> AsyncGenerator[AsyncSession, None]:
    async with database.session() as session:
        yield session


async def get_auth_service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthService:
    return AuthService(session, settings)


def parse_ip(raw: str) -> str:
    """Нормализованный адрес или пустая строка, если пришёл не адрес.

    Всё, что попадает сюда, — текст из заголовка, то есть в худшем случае
    произвольная строка от клиента. Без разбора она уезжала в базу как есть и
    показывалась человеку в «Активных сессиях» под видом IP.
    """
    value = raw.strip()
    if not value:
        return ""
    # Порт у IPv4 и скобки у IPv6 в цепочке допустимы (RFC 7239); nginx их не
    # ставит, но заголовок приходит снаружи, и разбор не должен на это полагаться.
    if value.startswith("[") and "]" in value:
        value = value[1 : value.index("]")]
    elif value.count(":") == 1 and value.count(".") == 3:
        value = value.split(":", 1)[0]
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        return ""
    # ::ffff:203.0.113.7 — тот же IPv4; человеку он понятнее без обёртки.
    mapped = getattr(parsed, "ipv4_mapped", None)
    return str(mapped or parsed)


def client_ip(request: Request | None) -> str:
    """Адрес, который видел доверенный прокси, — а не тот, что назвал клиент.

    Источники перебираются от надёжного к слабому. `X-Real-IP` ставит
    api-gateway, и он же вычищает одноимённый заголовок из входящего запроса, —
    подделать его из браузера нельзя. `X-Forwarded-For` — цепочка, и доверять в
    ней можно только правому концу: каждый хоп дописывает справа адрес своего
    собеседника, а всё, что левее, пришло со слов клиента. Раньше отсюда брался
    как раз левый элемент, поэтому в историю сессий попадало то, что прислали в
    заголовке. Адрес сокета остаётся для прямых подключений и тестов.
    """
    if request is None:
        return ""
    real = parse_ip(request.headers.get("x-real-ip", ""))
    if real:
        return real
    forwarded = request.headers.get("x-forwarded-for", "")
    for hop in reversed(forwarded.split(",")):
        candidate = parse_ip(hop)
        if candidate:
            return candidate
    return parse_ip(request.client.host if request.client else "")


def request_context(request: Request | None) -> dict[str, str]:
    if request is None:
        return {}
    ctx: dict[str, str] = {}
    ip = client_ip(request)
    if ip:
        ctx["ip"] = ip
    ua = request.headers.get("user-agent", "")
    if ua:
        ctx["user_agent"] = ua[:255]
    return ctx


async def get_current_identity(
    users_access_token: str | None = Cookie(default=None, alias=ACCESS_COOKIE),
    service: AuthService = Depends(get_auth_service),
) -> VerifiedIdentity:
    if not users_access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Вы не авторизованы"
        )
    identity = await service.verify(users_access_token)
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сессия истекла, войдите заново",
        )
    return identity


async def get_authorization_context(
    identity: VerifiedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> AuthorizationContext:
    """Загружает актуальные права и область пользователя для каждого запроса."""
    return await load_context(session, identity.user_id)


def require_permission(
    *allowed_permissions: str,
) -> Callable[..., Awaitable[VerifiedIdentity]]:
    allowed = set(allowed_permissions)

    async def dependency(
        identity: VerifiedIdentity = Depends(get_current_identity),
        context: AuthorizationContext = Depends(get_authorization_context),
    ) -> VerifiedIdentity:
        if allowed & context.permissions:
            return identity
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
        )

    return dependency


def require_scope(
    resource: str, action: str
) -> Callable[..., Awaitable[AuthorizationContext]]:

    async def dependency(
        context: AuthorizationContext = Depends(get_authorization_context),
    ) -> AuthorizationContext:
        if context.scope_for(resource, action) is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
            )
        return context

    return dependency


require_roles_view = require_permission(PERM_ROLES_VIEW_GLOBAL)

require_role_permissions_update = require_permission(
    PERM_ROLE_PERMISSIONS_UPDATE_GLOBAL
)


# an ordinary сотрудник must be able to look up a кафедра or a направление -- but what


async def require_structure_view(
    identity: VerifiedIdentity = Depends(get_current_identity),
) -> VerifiedIdentity:
    return identity


def require_internal_token(
    request: Request, settings: Settings = Depends(get_settings)
) -> None:
    if not settings.internal_service_token.strip():
        if settings.app_env.strip().lower() in {"prod", "production"}:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Служебная аутентификация не настроена",
            )
        return
    if not secrets.compare_digest(
        request.headers.get("x-internal-token", ""), settings.internal_service_token
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Неверный служебный токен"
        )
