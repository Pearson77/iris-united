from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from application.services.sync_application_service import SyncApplicationService
from config import get_settings
from core.datetime import utcnow
from infrastructure.cache import CacheNamespace, NamespaceCache
from presentation.api.dependencies import (
    get_namespace_cache,
    get_sync_application_service,
    require_admission_data,
)
from workers.tasks import sync_all_sources_task

router = APIRouter(prefix="/sync", tags=["sync"])


def _ensure_sync_enabled() -> None:
    if not get_settings().admission_sync_enabled:
        raise HTTPException(
            status_code=409,
            detail="Приёмная кампания завершена, обновление статистики отключено",
        )


def _request_actor(request: Request) -> dict[str, object]:
    raw_id = request.headers.get("x-user-id", "")
    return {
        "actor_type": "admin",
        "actor_id": int(raw_id) if raw_id.isdigit() else None,
        "actor_name": request.headers.get("x-user-name", ""),
    }


@router.post("/run", dependencies=[Depends(require_admission_data)])
async def sync_run(
    request: Request,
    edu_level: int | None = Query(default=None),
    cache: NamespaceCache = Depends(get_namespace_cache),
) -> dict[str, object]:
    _ensure_sync_enabled()
    # edu_level не задан — синкаем все уровни (прежнее поведение); 2 — только
    # бакалавриат, 5 — только магистратура.
    task = await sync_all_sources_task.kiq(edu_level, _request_actor(request))
    await cache.invalidate(
        CacheNamespace.STATS,
        CacheNamespace.COMPARISON,
        CacheNamespace.SITE_UPDATES,
        CacheNamespace.SYNC,
        CacheNamespace.HEALTH,
    )
    return {
        "queued": True,
        "task_id": task.task_id,
        "requested_at": utcnow().isoformat(),
    }


@router.post("/run/{source_id}", dependencies=[Depends(require_admission_data)])
async def sync_run_source(
    source_id: str,
    request: Request,
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: SyncApplicationService = Depends(get_sync_application_service),
) -> dict[str, object]:
    _ensure_sync_enabled()
    result = service.run_source(source_id, actor=_request_actor(request))
    await cache.invalidate(
        CacheNamespace.STATS,
        CacheNamespace.COMPARISON,
        CacheNamespace.SYNC,
        CacheNamespace.HEALTH,
    )
    return result


@router.get("/status", dependencies=[Depends(require_admission_data)])
async def sync_status_route(
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: SyncApplicationService = Depends(get_sync_application_service),
) -> dict[str, object]:
    result = await cache.get_or_set(
        CacheNamespace.SYNC,
        ("status",),
        lambda: _immediate(service.status()),
        expire=30,
    )
    return {**result, "sync_enabled": get_settings().admission_sync_enabled}


async def _immediate(value):
    return value
