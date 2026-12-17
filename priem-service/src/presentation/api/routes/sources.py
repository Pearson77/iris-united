from __future__ import annotations

from fastapi import APIRouter, Body, Depends

from application.services.source_application_service import SourceApplicationService
from infrastructure.cache import CacheNamespace, NamespaceCache
from presentation.api.dependencies import (
    get_namespace_cache,
    get_source_application_service,
    require_admission_data,
    require_integrations_manage,
)
from presentation.api.execution import run_sync

router = APIRouter(prefix="/sources", tags=["sources"])


# Состояние источников отображается на вкладке «Данные».
@router.get("", dependencies=[Depends(require_admission_data)])
async def sources(
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: SourceApplicationService = Depends(get_source_application_service),
) -> list[dict[str, object]]:
    """Возвращает список источников."""
    return await cache.get_or_set(
        CacheNamespace.SOURCES,
        ("list",),
        lambda: run_sync(service.list_sources),
        expire=120,
    )


@router.put("/{source_id}", dependencies=[Depends(require_integrations_manage)])
async def sources_update(
    source_id: str,
    payload: dict[str, object] = Body(default={}),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: SourceApplicationService = Depends(get_source_application_service),
) -> dict[str, object]:
    """Обновляет настройки источника."""
    result = await run_sync(service.update_source, source_id, payload)
    await cache.invalidate(
        CacheNamespace.SOURCES,
        CacheNamespace.STATS,
        CacheNamespace.COMPARISON,
        CacheNamespace.HEALTH,
    )
    return result


@router.post(
    "/{source_id}/test-fetch", dependencies=[Depends(require_integrations_manage)]
)
def sources_test_fetch(
    source_id: str,
    service: SourceApplicationService = Depends(get_source_application_service),
) -> dict[str, object]:
    """Проверяет загрузку выбранного источника."""
    return service.test_fetch_source(source_id)
