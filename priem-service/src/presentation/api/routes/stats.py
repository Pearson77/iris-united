from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from application.services.stats_application_service import StatsApplicationService
from infrastructure.cache import CacheNamespace, NamespaceCache
from presentation.api.dependencies import (
    get_namespace_cache,
    get_paid_stats_application_service,
    get_stats_application_service,
    require_admission_view,
)
from presentation.api.execution import run_sync

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/daily", dependencies=[Depends(require_admission_view)])
async def stats_daily(
    date_value: str | None = Query(default=None, alias="date"),
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_stats_application_service),
) -> dict[str, object]:
    """Возвращает дневную статистику бюджетного приёма."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("daily", date_value, edu_level),
        lambda: run_sync(service.daily_stats_by_date, date_value, edu_level),
        expire=120,
    )


@router.get("/daily/latest", dependencies=[Depends(require_admission_view)])
async def stats_latest(
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_stats_application_service),
) -> dict[str, object]:
    """Возвращает последнюю бюджетную статистику."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("latest", edu_level),
        lambda: run_sync(service.latest_daily_stats, edu_level),
        expire=60,
    )


@router.get("/daily/range", dependencies=[Depends(require_admission_view)])
async def stats_daily_range(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None, alias="to"),
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_stats_application_service),
) -> dict[str, object]:
    """Возвращает бюджетную статистику за период."""
    parsed_from = None if from_ is None else date.fromisoformat(from_)
    parsed_to = None if to is None else date.fromisoformat(to)
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("range", from_, to, edu_level),
        lambda: run_sync(service.daily_range, parsed_from, parsed_to, edu_level),
        expire=120,
    )


@router.get("/daily/final-period", dependencies=[Depends(require_admission_view)])
async def stats_daily_final_period(
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_stats_application_service),
) -> dict[str, object]:
    """Возвращает зафиксированный период бюджетного приёма."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("final-period", edu_level),
        lambda: run_sync(service.final_period, edu_level),
        expire=120,
    )


@router.get("/paid/daily", dependencies=[Depends(require_admission_view)])
async def stats_paid_daily(
    date_value: str | None = Query(default=None, alias="date"),
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_paid_stats_application_service),
) -> dict[str, object]:
    """Возвращает дневную статистику платного приёма."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("paid-daily", date_value, edu_level),
        lambda: run_sync(service.daily_stats_by_date, date_value, edu_level),
        expire=120,
    )


@router.get("/paid/daily/latest", dependencies=[Depends(require_admission_view)])
async def stats_paid_latest(
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_paid_stats_application_service),
) -> dict[str, object]:
    """Возвращает последнюю платную статистику."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("paid-latest", edu_level),
        lambda: run_sync(service.latest_daily_stats, edu_level),
        expire=60,
    )


@router.get("/paid/daily/final-period", dependencies=[Depends(require_admission_view)])
async def stats_paid_final_period(
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_paid_stats_application_service),
) -> dict[str, object]:
    """Возвращает архивный график платного приёма."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("paid-final-period", edu_level),
        lambda: run_sync(service.final_period, edu_level),
        expire=120,
    )


@router.get("/paid/daily/range", dependencies=[Depends(require_admission_view)])
async def stats_paid_daily_range(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None, alias="to"),
    edu_level: int = Query(default=2),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_paid_stats_application_service),
) -> dict[str, object]:
    """Возвращает платную статистику за период."""
    parsed_from = None if from_ is None else date.fromisoformat(from_)
    parsed_to = None if to is None else date.fromisoformat(to)
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("paid-range", from_, to, edu_level),
        lambda: run_sync(service.daily_range, parsed_from, parsed_to, edu_level),
        expire=120,
    )


@router.get("/directions/{source_id}", dependencies=[Depends(require_admission_view)])
async def stats_direction_detail(
    source_id: str,
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: StatsApplicationService = Depends(get_stats_application_service),
) -> dict[str, object]:
    """Возвращает детальную статистику направления."""
    return await cache.get_or_set(
        CacheNamespace.STATS,
        ("direction-detail", source_id),
        lambda: run_sync(service.direction_detail, source_id),
        expire=120,
    )
