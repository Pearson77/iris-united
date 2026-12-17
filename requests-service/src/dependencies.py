from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.authorization import (
    RequestsContext,
    actor_id_from_request,
    actor_name_from_request,
    permissions_from_request,
    require_section,
    roles_from_request,
)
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


def get_proactive_client(request: Request):
    return getattr(request.app.state, "proactive_client", None)


async def get_context(request: Request) -> RequestsContext:
    """Права из заголовков шлюза плюс ФИО из users-service."""
    context = RequestsContext(
        actor_id=actor_id_from_request(request),
        actor_name=actor_name_from_request(request),
        permissions=permissions_from_request(request),
        roles=roles_from_request(request),
    )
    if context.actor_id is None:
        return context
    users_client = getattr(request.app.state, "users_client", None)
    if users_client is None:
        return context
    payload = await users_client.get_authorization_context(context.actor_id)
    if payload.get("is_active"):
        context.departments = set(payload.get("managed_subdivision_ids") or [])
        context.study_department = payload.get("study_department_id")
    context.actor_full_name = str(payload.get("full_name") or "")
    return context


async def require_section_access(
    context: RequestsContext = Depends(get_context),
) -> RequestsContext:
    if context.actor_id is None and not context.permissions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Вы не авторизованы"
        )
    require_section(context)
    return context
