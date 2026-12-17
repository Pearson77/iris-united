from __future__ import annotations

from fastapi import APIRouter, Depends

from application.services.health_application_service import HealthApplicationService
from infrastructure.cache import CacheNamespace, NamespaceCache
from presentation.api.dependencies import (
    get_health_application_service,
    get_namespace_cache,
)
from presentation.api.execution import run_sync

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: HealthApplicationService = Depends(get_health_application_service),
) -> dict[str, object]:
    return await cache.get_or_set(
        CacheNamespace.HEALTH,
        ("health",),
        lambda: run_sync(service.payload),
        expire=30,
    )
