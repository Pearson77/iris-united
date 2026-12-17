from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.dependencies import get_db_session, require_permission
from src.reads import list_webhook_events

router = APIRouter(
    prefix="/bot-hooks",
    tags=["bot-hooks"],
    dependencies=[Depends(require_permission("audit.bot_hooks.view.global"))],
)


@router.get("")
async def get_webhook_logs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    update_type: str | None = Query(default=None, max_length=64),
    signature_valid: bool | None = Query(default=None),
    created_from: datetime | None = Query(default=None, alias="from_date"),
    created_to: datetime | None = Query(default=None, alias="to_date"),
    search: str | None = Query(default=None, max_length=500),
    service: str | None = Query(default=None, max_length=32),
    cursor_received_at: datetime | None = Query(default=None),
    cursor_id: int | None = Query(default=None, ge=1),
    session: AsyncSession | None = Depends(get_db_session),
):
    if session is None:
        return {"items": [], "total": 0}
    return await list_webhook_events(
        session,
        limit=limit,
        offset=offset,
        update_type=update_type,
        signature_valid=signature_valid,
        created_from=created_from,
        created_to=created_to,
        search=search,
        service=service,
        cursor_received_at=cursor_received_at,
        cursor_id=cursor_id,
    )
