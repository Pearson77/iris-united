from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, is_dataclass, replace
from datetime import date, datetime
from typing import Any

from config import get_settings
from core.datetime import utcnow
from dependencies import (
    get_bot_application_service,
    get_historical_application_service,
    get_site_update_application_service,
    get_sync_application_service,
)
from infrastructure.cache import CacheNamespace, NamespaceCache

from .scheduler import decide_schedule
from .taskiq_app import broker

logger = logging.getLogger(__name__)


def _sync_disabled_payload() -> dict[str, object] | None:
    if get_settings().admission_sync_enabled:
        return None
    return {
        "disabled": True,
        "reason": "admission_campaign_closed",
        "requested_at": utcnow().isoformat(),
    }


def _json_safe(value: Any) -> Any:
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _sync_result_payload(sync_result: object) -> dict[str, object]:
    if not isinstance(sync_result, dict):
        return {"result": _json_safe(sync_result)}
    snapshot = sync_result.get("snapshot")
    fetch = sync_result.get("fetch")
    return {
        "snapshot": _json_safe(snapshot),
        "fetch": _json_safe(fetch),
    }


def _sync_results_payload(sync_results: list[object]) -> list[dict[str, object]]:
    return [_sync_result_payload(item) for item in sync_results]


def _record_site_update(sync_results: list[object]) -> dict[str, object]:
    try:
        return get_site_update_application_service().record_update_if_changed(
            sync_results
        )
    except Exception as exc:
        logger.exception("site update detection failed")
        return {"updated": False, "reason": "error", "error": str(exc)}


def _invalidate_sync_cache() -> None:
    async def invalidate() -> None:
        cache = NamespaceCache()
        await cache.initialize()
        try:
            await cache.invalidate(
                CacheNamespace.STATS,
                CacheNamespace.COMPARISON,
                CacheNamespace.SITE_UPDATES,
                CacheNamespace.SYNC,
                CacheNamespace.HEALTH,
            )
        finally:
            await cache.close()

    try:
        asyncio.run(invalidate())
    except Exception:
        logger.exception("sync cache invalidation failed")


def _sync_all_sources(
    edu_level: int | None = None,
    actor: dict[str, object] | None = None,
) -> dict[str, object]:
    if disabled := _sync_disabled_payload():
        return disabled
    result = get_sync_application_service().run_all(edu_level, actor=actor)
    result["site_update"] = _record_site_update(result["results"])
    _invalidate_sync_cache()
    return {
        "results": _sync_results_payload(result["results"]),
        "site_update": _json_safe(result["site_update"]),
        "requested_at": _json_safe(result.get("requested_at")),
    }


@broker.task(task_name="priem.sync_all_sources")
async def sync_all_sources_task(
    edu_level: int | None = None,
    actor: dict[str, object] | None = None,
) -> dict[str, object]:
    return await asyncio.to_thread(_sync_all_sources, edu_level, actor)


def _scheduled_daily_report() -> dict[str, object]:
    """Формирует и отправляет плановый ежедневный отчёт."""
    if disabled := _sync_disabled_payload():
        return {"sent": False, **disabled}
    sync_service = get_sync_application_service()
    sync_payload = sync_service.run_all()
    sync_result = sync_payload["results"]
    _record_site_update(sync_result)
    bot_service = get_bot_application_service()
    bot_settings = bot_service.get_settings_model()
    if not bot_settings.enabled or not bot_settings.schedule_enabled:
        return {
            "sent": False,
            "reason": "schedule_disabled",
            "sync": {"results": sync_result},
        }
    if len(sync_result) != sync_service.enabled_sources_count():
        if bot_settings.send_on_failed_sync:
            bot_service.send_alert(
                text="Daily report skipped because sync finished with errors."
            )
        return {
            "sent": False,
            "reason": "sync_failed",
            "sync": {"results": _sync_results_payload(sync_result)},
        }
    export_format = (
        bot_settings.report_format
        if bot_settings.report_format in {"png", "xlsx"}
        else "png"
    )
    response = bot_service.send_daily(format_name=export_format)
    return {
        "sent": True,
        "export_format": export_format,
        "sync": {"results": _sync_results_payload(sync_result)},
        "response": _json_safe(response),
    }


@broker.task(task_name="priem.scheduled_daily_report")
async def scheduled_daily_report_task() -> dict[str, object]:
    return await asyncio.to_thread(_scheduled_daily_report)


def _historical_baselines_count() -> dict[str, object]:
    """Сохраняет число исторических базовых значений."""
    return {
        "count": get_historical_application_service().count_historical(),
        "requested_at": utcnow().isoformat(),
    }


@broker.task(task_name="priem.historical_baselines_count")
async def historical_baselines_count_task() -> dict[str, object]:
    return await asyncio.to_thread(_historical_baselines_count)


def _scheduled_cycle() -> dict[str, object]:
    """Запускает очередной цикл планировщика."""
    if disabled := _sync_disabled_payload():
        return {
            "schedule": {"should_sync": False, "should_send_report": False},
            **disabled,
        }
    settings = get_settings()
    sync_service = get_sync_application_service()
    bot_service = get_bot_application_service()
    bot_settings = bot_service.get_settings_model()
    decision = decide_schedule(
        last_sync_at=sync_service.latest_snapshot_captured_at(),
        now=utcnow(),
        interval_seconds=bot_settings.sync_interval_seconds
        or settings.sync_interval_seconds,
        final_snapshot_time=settings.final_snapshot_time,
        timezone_name=settings.app_timezone,
    )
    result: dict[str, object] = {
        "schedule": {
            "should_sync": decision.should_sync,
            "should_send_report": decision.should_send_report,
            "local_now": decision.local_now.isoformat(),
        }
    }
    if decision.should_sync:
        sync_results = sync_service.run_all()["results"]
        result["sync"] = _sync_results_payload(sync_results)
        result["site_update"] = _record_site_update(sync_results)
    else:
        sync_results = []
    sync_ok = len(sync_results) == sync_service.enabled_sources_count()
    if not sync_ok and bot_settings.send_on_failed_sync:
        bot_service.send_alert(
            text="Scheduled report skipped because sync finished with errors."
        )
    if (
        decision.should_send_report
        and sync_ok
        and bot_settings.enabled
        and bot_settings.schedule_enabled
        and bot_settings.last_report_snapshot_date
        != decision.local_now.date().isoformat()
    ):
        export_format = (
            bot_settings.report_format
            if bot_settings.report_format in {"png", "xlsx"}
            else "png"
        )
        result["report"] = _json_safe(bot_service.send_daily(format_name=export_format))
        # Меняется только отметка дня: `replace` переносит остальные поля как
        # есть, поэтому новые настройки не теряются при отправке отчёта.
        bot_service.update_settings_model(
            replace(
                bot_settings,
                last_report_snapshot_date=decision.local_now.date().isoformat(),
            )
        )
    return result


@broker.task(
    task_name="priem.scheduled_cycle",
    schedule=[
        {
            "interval": get_settings().sync_interval_seconds,
            "schedule_id": "priem-scheduled-cycle",
        }
    ],
)
async def scheduled_cycle_task() -> dict[str, object]:
    return await asyncio.to_thread(_scheduled_cycle)
