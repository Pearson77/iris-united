from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.authorization import (
    ProactiveContext,
    actor_id_from_request,
    actor_name_from_request,
    permissions_from_request,
    require_section,
    roles_from_request,
)
from src.config import Settings, get_settings
from src.core.database import Database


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


def get_users_client(request: Request):
    return getattr(request.app.state, "users_client", None)


def get_files_client(request: Request):
    return getattr(request.app.state, "files_client", None)


def get_sender_client(request: Request):
    return getattr(request.app.state, "sender_client", None)


async def get_context(request: Request) -> ProactiveContext:
    """Права из заголовков шлюза плюс ФИО из users-service."""
    context = ProactiveContext(
        actor_id=actor_id_from_request(request),
        actor_name=actor_name_from_request(request),
        permissions=permissions_from_request(request),
        roles=roles_from_request(request),
    )
    if context.actor_id is None or context.actor_id <= 0:
        context.permissions = set()
        return context
    users_client = getattr(request.app.state, "users_client", None)
    if users_client is None:
        context.permissions = set()
        return context
    payload = await users_client.get_authorization_context(context.actor_id)
    context.actor_full_name = str(payload.get("full_name") or "")
    trusted = payload.get('found') and payload.get('is_active', False) and payload.get('profile_id') == context.actor_id
    context.permissions = set(payload.get("permissions") or []) if trusted else set()
    context.roles = set(payload.get("role_codes") or [])
    if trusted:
        context.subdivision_ids = {int(value) for value in payload.get("proactive_view_subdivision_ids", payload.get("managed_subdivision_ids", []))}
    return context


async def require_section_access(
    context: ProactiveContext = Depends(get_context),
) -> ProactiveContext:
    if context.actor_id is None and not context.permissions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Вы не авторизованы"
        )
    require_section(context)
    return context


def require_internal_token(
    request: Request, settings: Settings = Depends(get_settings)
) -> None:
    """Служебные маршруты: их зовут events-, users- и requests-service.

    Шлюз `/internal` наружу не публикует, но токен проверяется всё равно — сеть
    `iris` общая для всех контейнеров.
    """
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
