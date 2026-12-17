from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.authorization import (
    ScienceContext,
    actor_id_from_request,
    actor_name_from_request,
    permissions_from_request,
    require_section,
)
from src.config import Settings, get_settings
from src.core.database import Database
from src.services.users_client import UsersClient


def get_database(request: Request) -> Database:
    return request.app.state.database


async def get_db_session(
    database: Database = Depends(get_database),
) -> AsyncGenerator[AsyncSession, None]:
    async with database.session() as session:
        yield session


def get_users_client(request: Request) -> UsersClient | None:
    return getattr(request.app.state, "users_client", None)


async def get_context(request: Request) -> ScienceContext:
    """Права из заголовков шлюза плюс подразделения из users-service."""
    context = ScienceContext(
        actor_id=actor_id_from_request(request),
        actor_name=actor_name_from_request(request),
        permissions=permissions_from_request(request),
    )
    if context.actor_id is None:
        context.permissions.clear()
        return context
    users_client = get_users_client(request)
    if users_client is None:
        context.permissions.clear()
        return context
    payload = await users_client.get_authorization_context(context.actor_id)
    if not payload.get("found") or payload.get("is_active") is not True or payload.get("profile_id") != context.actor_id:
        context.permissions.clear()
        return context
    # Intersect fresh authority with gateway claims: neither stale tokens nor
    # untrusted request role headers can broaden the current user's privileges.
    context.permissions.intersection_update(payload.get("permissions", []))
    context.role_codes = {str(value) for value in payload.get("role_codes", [])}
    context.subdivision_ids = {int(value) for value in payload.get("science_view_subdivision_ids", [])}
    context.confirmation_subdivision_ids = {int(value) for value in payload.get("science_confirm_subdivision_ids", [])}
    context.actor_full_name = str(payload.get("full_name") or "")
    return context


async def require_section_access(
    context: ScienceContext = Depends(get_context),
) -> ScienceContext:
    if context.actor_id is None and not context.permissions:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Вы не авторизованы")
    require_section(context)
    return context


def require_internal_token(request: Request, settings: Settings = Depends(get_settings)) -> None:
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
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Неверный служебный токен")
