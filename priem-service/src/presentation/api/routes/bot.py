from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException

from application.services.bot_application_service import BotApplicationService
from infrastructure.cache import CacheNamespace, NamespaceCache
from infrastructure.clients.users_client import UsersApiError
from presentation.api.dependencies import (
    get_bot_application_service,
    get_namespace_cache,
    require_bots_manage,
    require_bots_view,
)
from presentation.api.execution import run_sync

router = APIRouter(prefix="/bot", tags=["bot"])


def _normalize_format(value: str | None) -> str:
    return value if value in {"png", "xlsx"} else "png"


# Ручная отправка отчёта доступна только администраторам ботов.
@router.post("/send-daily", dependencies=[Depends(require_bots_manage)])
def bot_send_daily(
    user_id: str | None = None,
    format: str | None = None,
    service: BotApplicationService = Depends(get_bot_application_service),
) -> dict[str, object]:
    """Отправляет ежедневный отчёт через бота."""
    return service.send_daily(user_id=user_id, format_name=_normalize_format(format))


@router.post("/send-comparison", dependencies=[Depends(require_bots_manage)])
def bot_send_comparison(
    user_id: str | None = None,
    format: str | None = None,
    service: BotApplicationService = Depends(get_bot_application_service),
) -> dict[str, object]:
    """Отправляет сравнительный отчёт через бота."""
    return service.send_comparison(
        user_id=user_id, format_name=_normalize_format(format)
    )


# Настройки доступны для чтения отдельно от их изменения.
@router.get("/settings", dependencies=[Depends(require_bots_view)])
async def bot_settings(
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: BotApplicationService = Depends(get_bot_application_service),
) -> dict[str, object]:
    """Возвращает настройки отчётов бота."""
    return await cache.get_or_set(
        CacheNamespace.BOT,
        ("settings",),
        lambda: run_sync(service.get_settings),
    )


# Каталог ролей для выбора получателей отчётов. Свой маршрут, а не users-service
# напрямую: страница настроек живёт под правами ботов, а публичный `/roles`
# закрыт правом на управление доступом, которого у администратора ботов может и
# не быть.
@router.get("/report-roles", dependencies=[Depends(require_bots_view)])
async def bot_report_roles(
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: BotApplicationService = Depends(get_bot_application_service),
) -> dict[str, object]:
    """Возвращает роли системы, доступные как получатели отчётов."""
    try:
        return await cache.get_or_set(
            CacheNamespace.BOT,
            ("report-roles",),
            lambda: run_sync(service.list_report_roles),
        )
    except UsersApiError as exc:
        raise HTTPException(
            status_code=502, detail="Каталог ролей недоступен"
        ) from exc


@router.put("/settings", dependencies=[Depends(require_bots_manage)])
async def bot_settings_update(
    payload: dict[str, object] = Body(default={}),
    cache: NamespaceCache = Depends(get_namespace_cache),
    service: BotApplicationService = Depends(get_bot_application_service),
) -> dict[str, object]:
    """Обновляет настройки отчётов бота."""
    result = await run_sync(service.update_settings, payload)
    await cache.invalidate(CacheNamespace.BOT)
    return result
