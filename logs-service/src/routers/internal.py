from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.dependencies import get_db_session, require_internal_token
from src.reads import list_action_logs

router = APIRouter(
    prefix="/internal/action-logs",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
)


@router.get("/entity")
async def entity_history(
    service: str = Query(min_length=1, max_length=32),
    entity_type: str = Query(min_length=1, max_length=120),
    entity_id: int = Query(ge=1),
    limit: int = Query(100, ge=1, le=200),
    session: AsyncSession | None = Depends(get_db_session),
):
    """История одной сущности для сервиса-владельца.

    Права на журнал здесь не проверяются: вызывающий сервис сам решает, кто
    видит его сущность (мероприятие видит тот, кто видит мероприятие), и
    отдаёт историю только ему. Сервис и тип обязательны -- без них одинаковые
    id разных сервисов перемешались бы.
    """
    if session is None:
        return {"items": [], "total": 0}
    return await list_action_logs(
        session,
        limit=limit,
        service=service,
        entity_type=entity_type,
        entity_id=entity_id,
    )
