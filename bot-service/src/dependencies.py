from __future__ import annotations

import secrets
from collections.abc import Callable

from fastapi import Depends, Header, HTTPException, Request, status

from src.channels.max.client import MaxClient
from src.channels.telegram.client import TelegramClient
from src.config import Settings, get_settings
from src.routing import InternalRouter
from src.services.webhook_service import WebhookAdminService, WebhookSettings


def get_max_client(request: Request) -> MaxClient:
    return request.app.state.max_client


def get_telegram_client(request: Request) -> TelegramClient:
    return request.app.state.telegram_client


def get_max_router(request: Request) -> InternalRouter:
    return request.app.state.max_router


def get_telegram_router(request: Request) -> InternalRouter:
    return request.app.state.telegram_router


def get_webhook_settings(request: Request) -> WebhookSettings:
    return request.app.state.webhook_settings


def get_webhook_admin(request: Request) -> WebhookAdminService:
    return request.app.state.webhook_admin


def require_internal_token(
    x_internal_token: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    if not settings.internal_service_token.strip():
        if settings.app_env.strip().lower() in {"prod", "production"}:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Служебная аутентификация не настроена",
            )
        return
    if not secrets.compare_digest(
        x_internal_token or "", settings.internal_service_token
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Неверный служебный токен"
        )


def _permissions(request: Request) -> set[str]:
    raw = request.headers.get("x-user-permissions", "")
    return {p.strip() for p in raw.split(",") if p.strip()}


def require_permission(*allowed: str) -> Callable[[Request], None]:
    needed = set(allowed) | {"system.admin"}

    def dependency(request: Request) -> None:
        if needed & _permissions(request):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав"
        )

    return dependency


def current_user_id(request: Request) -> int | None:
    raw = request.headers.get("x-user-id", "")
    return int(raw) if raw.isdigit() else None
