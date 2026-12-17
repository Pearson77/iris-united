from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.dependencies import _permissions, get_db_session, require_permission
from src.reads import list_action_logs

router = APIRouter(
    prefix="/action-logs",
    tags=["action-logs"],
    dependencies=[Depends(require_permission("audit.actions.view.global"))],
)


@router.get("")
async def get_action_logs(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    service: str | None = Query(default=None, max_length=32),
    action: str | None = Query(default=None, max_length=120),
    entity_type: str | None = Query(default=None, max_length=120),
    actor_type: str | None = Query(default=None, max_length=32),
    actor_name: str | None = Query(default=None, max_length=255),
    actor_id: int | None = Query(default=None, ge=1),
    created_from: datetime | None = Query(default=None, alias="from_date"),
    created_to: datetime | None = Query(default=None, alias="to_date"),
    search: str | None = Query(default=None, max_length=500),
    cursor_created_at: datetime | None = Query(default=None),
    cursor_id: int | None = Query(default=None, ge=1),
    session: AsyncSession | None = Depends(get_db_session),
):
    if session is None:
        return {"items": [], "total": 0}

    perms = _permissions(request)
    if "audit.bot_hooks.view.global" not in perms and "system.admin" not in perms:
        service = "sender"
    return await list_action_logs(
        session,
        limit=limit,
        offset=offset,
        service=service,
        action=action,
        entity_type=entity_type,
        actor_type=actor_type,
        actor_name=actor_name,
        actor_id=actor_id,
        created_from=created_from,
        created_to=created_to,
        search=search,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
    )
