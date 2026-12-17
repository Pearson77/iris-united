from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from src.api.authorization import SCOPE_GLOBAL, SCOPE_UNIT, SenderContext, forbidden
from src.api.dependencies import (
    get_actor_id,
    get_actor_name,
    get_broadcast_service,
    get_recurrence_service,
    get_sender_context,
    require_admin,
)
from src.repositories.broadcast_repository import BroadcastRepository
from src.services.broadcast_service import BroadcastService
from src.services.recurrence_service import RecurrenceService

logger = logging.getLogger(__name__)


#


router = APIRouter(
    prefix="/broadcasts/recurrences",
    tags=["recurrences"],
    dependencies=[Depends(require_admin)],
)


class RecurrenceCreate(BaseModel):
    broadcast_id: int
    frequency: str
    run_time: str
    days_of_week: list[int] = Field(default_factory=list)
    is_active: bool = True


class RecurrenceUpdate(BaseModel):
    frequency: str
    run_time: str
    days_of_week: list[int] = Field(default_factory=list)
    is_active: bool = True


class RecurrenceToggle(BaseModel):
    is_active: bool


async def _require_template_access(
    broadcasts: BroadcastService, context: SenderContext, broadcast_id: int
) -> dict:
    broadcast = await broadcasts.get(broadcast_id)
    if not broadcast:
        raise HTTPException(status_code=404, detail="Рассылка не найдена")
    if not context.can_manage_broadcast(broadcast):
        raise forbidden("Изменять расписание этой рассылки вам недоступно")
    return broadcast


async def _require_recurrence_access(
    service: RecurrenceService,
    broadcasts: BroadcastService,
    context: SenderContext,
    recurrence_id: int,
) -> dict:
    recurrence = await service.get(recurrence_id)
    if not recurrence:
        raise HTTPException(status_code=404, detail="Расписание не найдено")
    await _require_template_access(broadcasts, context, int(recurrence["broadcast_id"]))
    return recurrence


async def _drop_top_management_templates(
    items: list[dict],
    context: SenderContext,
    broadcasts: BroadcastService,
) -> list[dict]:
    """Убирает из списка шаблоны, чьи рассылки руководству кафедры не видны.

    Правило то же, что и у самих рассылок: институтские рассылки дирекции до
    кафедры не доходят. Ранг автора берётся у автора рассылки, а не расписания:
    видимость определяет рассылка.
    """
    if context.view_scope != SCOPE_UNIT or broadcasts.users_client is None:
        return items
    templates = {}
    for item in items:
        broadcast = await broadcasts.get(int(item["broadcast_id"]))
        if broadcast is not None:
            templates[item["id"]] = broadcast
    author_ids = [
        broadcast["created_by_id"]
        for broadcast in templates.values()
        if isinstance(broadcast.get("created_by_id"), int)
    ]
    levels = await broadcasts.users_client.get_profile_role_levels(author_ids)
    kept = []
    for item in items:
        broadcast = templates.get(item["id"])
        if broadcast is None:
            continue
        level = levels.get(broadcast.get("created_by_id"), 0)
        if context.passes_author_rank(broadcast, level):
            kept.append(item)
    return kept


@router.get("")
async def list_recurrences(
    request: Request,
    scope: str = Query("mine", pattern="^(mine|all)$"),
    author_id: int | None = Query(None),
    is_active: bool | None = Query(None),
    service: RecurrenceService = Depends(get_recurrence_service),
    broadcasts: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_id: int | None = Depends(get_actor_id),
):
    view_scope = context.view_scope
    if not view_scope:
        raise forbidden("Просмотр рассылок вам недоступен")
    if scope == "all":
        if view_scope not in (SCOPE_UNIT, SCOPE_GLOBAL):
            raise forbidden(
                "Просмотр чужих шаблонов доступен только с правами по подразделению или институту"
            )
        effective_author = author_id
    else:
        effective_author = actor_id
    if view_scope != SCOPE_GLOBAL and effective_author is None and scope != "all":
        raise forbidden("Не удалось определить пользователя")

    # Вкладка сужает выдачу, область доступа её ограничивает. Раньше ограничения
    # здесь не было вовсе: «Все шаблоны» отдавали расписания всего института
    # любому, у кого есть право на чужие рассылки по своей кафедре.
    if view_scope == SCOPE_GLOBAL:
        scope_author_id, scope_subdivision_ids = None, None
    elif view_scope == SCOPE_UNIT:
        scope_author_id, scope_subdivision_ids = (
            context.actor_id,
            set(context.subdivision_ids),
        )
    else:
        scope_author_id, scope_subdivision_ids = context.actor_id, set()
    if view_scope != SCOPE_GLOBAL and context.actor_id is None:
        raise forbidden("Не удалось определить пользователя")

    items = await service.list(
        author_id=effective_author,
        is_active=is_active,
        scope_author_id=scope_author_id,
        scope_subdivision_ids=scope_subdivision_ids,
    )
    return {"items": await _drop_top_management_templates(items, context, broadcasts)}


@router.post("")
async def create_recurrence(
    body: RecurrenceCreate,
    service: RecurrenceService = Depends(get_recurrence_service),
    broadcasts: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
    actor_name: str = Depends(get_actor_name),
    actor_id: int | None = Depends(get_actor_id),
):
    if (
        await BroadcastRepository(service.recurrence_repo.session).get_by_id(
            body.broadcast_id
        )
        is None
    ):
        raise HTTPException(status_code=404, detail="Рассылка не найдена")
    await _require_template_access(broadcasts, context, body.broadcast_id)
    try:
        return await service.create(
            broadcast_id=body.broadcast_id,
            frequency=body.frequency,
            run_time=body.run_time,
            days_of_week=body.days_of_week,
            is_active=body.is_active,
            created_by=actor_name,
            created_by_id=actor_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{recurrence_id}")
async def update_recurrence(
    recurrence_id: int,
    body: RecurrenceUpdate,
    service: RecurrenceService = Depends(get_recurrence_service),
    broadcasts: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _require_recurrence_access(service, broadcasts, context, recurrence_id)
    try:
        result = await service.update(
            recurrence_id,
            actor_id=context.actor_id,
            frequency=body.frequency,
            run_time=body.run_time,
            days_of_week=body.days_of_week,
            is_active=body.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.post("/{recurrence_id}/toggle")
async def toggle_recurrence(
    recurrence_id: int,
    body: RecurrenceToggle,
    service: RecurrenceService = Depends(get_recurrence_service),
    broadcasts: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _require_recurrence_access(service, broadcasts, context, recurrence_id)
    result = await service.set_active(recurrence_id, body.is_active, actor_id=context.actor_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.delete("/{recurrence_id}")
async def delete_recurrence(
    recurrence_id: int,
    service: RecurrenceService = Depends(get_recurrence_service),
    broadcasts: BroadcastService = Depends(get_broadcast_service),
    context: SenderContext = Depends(get_sender_context),
):
    await _require_recurrence_access(service, broadcasts, context, recurrence_id)
    result = await service.delete(recurrence_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result
