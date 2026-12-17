from __future__ import annotations

import secrets
from collections.abc import Callable

from fastapi import HTTPException, Request

from config import get_settings
from dependencies import (
    get_bot_application_service as get_bot_application_service,
    get_comparison_application_service as get_comparison_application_service,
    get_export_application_service as get_export_application_service,
    get_health_application_service as get_health_application_service,
    get_historical_application_service as get_historical_application_service,
    get_paid_comparison_application_service as get_paid_comparison_application_service,
    get_paid_stats_application_service as get_paid_stats_application_service,
    get_site_update_application_service as get_site_update_application_service,
    get_source_application_service as get_source_application_service,
    get_stats_application_service as get_stats_application_service,
    get_sync_application_service as get_sync_application_service,
)
from infrastructure.cache import NamespaceCache


def get_namespace_cache(request: Request) -> NamespaceCache:
    return request.app.state.namespace_cache


# Приёмная кампания использует два права: просмотр и управление данными.
# Экспорт входит в просмотр, а ручная синхронизация — в управление.
PERM_ADMISSION_VIEW = "admission.view"
PERM_ADMISSION_DATA_MANAGE = "admission.data.manage"
PERM_INTEGRATIONS_MANAGE = "integrations.manage.global"
PERM_BOTS_VIEW = "bots.view.global"
PERM_BOTS_MANAGE = "bots.manage.global"
PERM_SYSTEM_ADMIN = "system.admin"


def _permissions(request: Request) -> set[str]:
    """Извлекает вычисленные gateway права пользователя из заголовка."""
    raw = request.headers.get("x-user-permissions", "")
    return {code.strip() for code in raw.split(",") if code.strip()}


def require_permission(*allowed: str) -> Callable[[Request], str]:
    needed = set(allowed) | {PERM_SYSTEM_ADMIN}

    def dependency(request: Request) -> str:
        username = request.headers.get("x-user-name")
        permissions = _permissions(request)
        if not username or not permissions:
            raise HTTPException(status_code=401, detail="Требуется авторизация")
        if not permissions & needed:
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        return username

    return dependency


require_admission_view = require_permission(
    PERM_ADMISSION_VIEW, PERM_ADMISSION_DATA_MANAGE
)

require_admission_data = require_permission(PERM_ADMISSION_DATA_MANAGE)


require_integrations_manage = require_permission(PERM_INTEGRATIONS_MANAGE)

require_bots_view = require_permission(PERM_BOTS_VIEW, PERM_BOTS_MANAGE)
require_bots_manage = require_permission(PERM_BOTS_MANAGE)


def require_internal_token(request: Request) -> None:
    settings = get_settings()
    if not settings.internal_service_token.strip():
        if getattr(settings, "app_env", "development").strip().lower() in {
            "prod",
            "production",
        }:
            raise HTTPException(
                status_code=503, detail="Служебная аутентификация не настроена"
            )
        return
    if not secrets.compare_digest(
        request.headers.get("x-internal-token", ""), settings.internal_service_token
    ):
        raise HTTPException(status_code=403, detail="Неверный служебный токен")
