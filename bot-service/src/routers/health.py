from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.config import Settings, get_settings
from src.dependencies import get_webhook_settings
from src.services.webhook_service import WebhookSettings

router = APIRouter(tags=["health"])


def _channel_state(
    request: Request, channel: str, *, token_configured: bool, webhooks: WebhookSettings
) -> dict:
    config = webhooks.get(channel)
    return {
        "token_configured": token_configured,
        "bot_username": getattr(request.app.state, f"{channel}_bot_username", ""),
        "error": getattr(request.app.state, f"{channel}_bot_error", ""),
        "webhook": {
            "configured": bool(config.url),
            "url": config.url,
            # Совместимое поле: отдельного состояния «выключен» больше нет.
            "enabled": True,
            "secret_set": bool(config.secret),
            "last_status": config.last_status,
            "last_error": config.last_error,
        },
    }


@router.get("/health")
async def health(
    request: Request,
    settings: Settings = Depends(get_settings),
    webhooks: WebhookSettings = Depends(get_webhook_settings),
) -> dict:
    return {
        "status": "ok",
        # Пусто — хранилище настроек в порядке. Непусто — сервис поднялся, боты работают,
        # но настройки вебхуков читаются из окружения и не сохраняются из админки.
        "storage_error": request.app.state.webhook_settings.storage_error,
        "channels": {
            CHANNEL_MAX: _channel_state(
                request,
                CHANNEL_MAX,
                token_configured=bool(settings.max_bot_token),
                webhooks=webhooks,
            ),
            CHANNEL_TELEGRAM: _channel_state(
                request,
                CHANNEL_TELEGRAM,
                token_configured=bool(settings.telegram_bot_token),
                webhooks=webhooks,
            ),
        },
    }
