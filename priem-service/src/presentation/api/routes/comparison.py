from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends

from application.services.comparison_application_service import (
    ComparisonApplicationService,
)
from infrastructure.cache import CacheNamespace, NamespaceCache
from presentation.api.dependencies import (
    get_comparison_application_service,
    get_namespace_cache,
    get_paid_comparison_application_service,
    require_admission_view,
)
from presentation.api.execution import run_sync

router = APIRouter(prefix="/stats", tags=["comparison"])


@router.get("/comparison", dependencies=[Depends(require_admission_view)])
async def stats_comparison(
    date_value: str | None = None,
    baseline_year: int | None = None,
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: ComparisonApplicationService = Depends(get_comparison_application_service),
) -> dict[str, object]:
    """Возвращает сравнение бюджетных показателей."""
    parsed_date = None if date_value is None else date.fromisoformat(date_value)
    return await cache.get_or_set(
        CacheNamespace.COMPARISON,
        ("comparison", date_value, baseline_year),
        lambda: run_sync(service.compare_snapshot, parsed_date, baseline_year),
        expire=120,
    )


@router.get("/paid/comparison", dependencies=[Depends(require_admission_view)])
async def stats_paid_comparison(
    date_value: str | None = None,
    baseline_year: int | None = None,
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: ComparisonApplicationService = Depends(
        get_paid_comparison_application_service
    ),
) -> dict[str, object]:
    """Возвращает сравнение платных показателей."""
    parsed_date = None if date_value is None else date.fromisoformat(date_value)
    return await cache.get_or_set(
        CacheNamespace.COMPARISON,
        ("paid-comparison", date_value, baseline_year),
        lambda: run_sync(service.compare_snapshot, parsed_date, baseline_year),
        expire=120,
    )
