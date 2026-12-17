from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.authorization import (
    EventsContext,
    actor_id_from_request,
    actor_name_from_request,
    permissions_from_request,
    require_section,
)
from src.config import Settings, get_settings
from src.core.database import Database
from src.services.files_client import FilesClient
from src.services.users_client import UsersClient


def get_database(request: Request) -> Database:
    return request.app.state.database


async def get_db_session(
    database: Database = Depends(get_database),
) -> AsyncGenerator[AsyncSession, None]:
    async with database.session() as session:
        yield session


async def get_readonly_session(
    database: Database = Depends(get_database),
) -> AsyncGenerator[AsyncSession, None]:
    async with database.session(readonly=True) as session:
        yield session


def get_users_client(request: Request) -> UsersClient | None:
    return getattr(request.app.state, "users_client", None)


def get_files_client(request: Request) -> FilesClient | None:
    return getattr(request.app.state, "files_client", None)


def get_ai_client(request: Request):
    """Клиент нейросети или None, если распознавание выключено."""
    return getattr(request.app.state, "ai_client", None)


def get_logs_client(request: Request):
    return getattr(request.app.state, "logs_client", None)


async def get_context(request: Request) -> EventsContext:
    """Права из заголовков шлюза плюс кафедры из users-service."""
    context = EventsContext(
        actor_id=actor_id_from_request(request),
        actor_name=actor_name_from_request(request),
        permissions=permissions_from_request(request),
    )
    if context.actor_id is None:
        context.permissions.clear()
        return context
    users_client = getattr(request.app.state, "users_client", None)
    if users_client is None:
        context.permissions.clear()
        return context
    payload = await users_client.get_authorization_context(context.actor_id)
    # The authenticated profile id is supplied by the gateway; current rights
    # and department bindings are authoritative in users-service. A stale
    # global header must not reopen a newly scoped/disabled account.
    context.permissions.clear()
    if not isinstance(payload,dict)or payload.get('found')is not True or payload.get('is_active')is not True or payload.get('profile_id') != context.actor_id:
        return context
    granted=payload.get('permissions')
    if isinstance(granted,list):context.permissions={code for code in granted if isinstance(code,str)and code}
    units=payload.get('subdivision_ids',[])
    if context.manage_scope=='unit'and 'managed_subdivision_ids'in payload:
        units=payload['managed_subdivision_ids']
    context.subdivision_ids={value for value in units if type(value)is int and value>0}if isinstance(units,list)else set()
    context.actor_full_name = str(payload.get("full_name") or "")
    return context


async def require_section_access(
    context: EventsContext = Depends(get_context),
) -> EventsContext:
    if context.actor_id is None and not context.permissions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Вы не авторизованы"
        )
    require_section(context)
    return context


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
