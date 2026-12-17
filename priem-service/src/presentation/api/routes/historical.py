from __future__ import annotations

from fastapi import APIRouter, Depends

from application.services.historical_application_service import (
    HistoricalApplicationService,
)
from infrastructure.cache import CacheNamespace, NamespaceCache
from presentation.api.dependencies import (
    get_historical_application_service,
    get_namespace_cache,
    require_admission_view,
    require_integrations_manage,
)
from presentation.api.execution import run_sync

router = APIRouter(prefix="/historical", tags=["historical"])


# Импорт и удаление базовых значений изменяют историю кампании.
@router.post("/import", dependencies=[Depends(require_integrations_manage)])
async def historical_import(
    path: str = "data/historical.xlsx",
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: HistoricalApplicationService = Depends(get_historical_application_service),
) -> dict[str, object]:
    """Импортирует исторические данные."""
    result = await run_sync(service.import_historical, path)
    await cache.invalidate(CacheNamespace.HISTORICAL, CacheNamespace.COMPARISON)
    return result


@router.get("", dependencies=[Depends(require_admission_view)])
async def historical_list(
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: HistoricalApplicationService = Depends(get_historical_application_service),
) -> dict[str, object]:
    """Возвращает список исторических срезов."""
    return await cache.get_or_set(
        CacheNamespace.HISTORICAL,
        ("list",),
        lambda: run_sync(service.list_historical),
        expire=120,
    )


@router.delete("/{baseline_id}", dependencies=[Depends(require_integrations_manage)])
async def historical_delete(
    baseline_id: int,
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: HistoricalApplicationService = Depends(get_historical_application_service),
) -> dict[str, object]:
    """Удаляет исторический срез."""
    result = await run_sync(service.delete_historical, baseline_id)
    await cache.invalidate(CacheNamespace.HISTORICAL, CacheNamespace.COMPARISON)
    return result
