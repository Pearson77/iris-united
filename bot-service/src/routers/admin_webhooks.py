
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from src.app_logger import get_app_logger
from src.channels import CHANNELS
from src.dependencies import (
    current_user_id,
    get_webhook_admin,
    get_webhook_settings,
    require_permission,
)
from src.services.webhook_service import WebhookAdminService, WebhookSettings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

VIEW = require_permission("bots.view.global", "bots.manage.global")
MANAGE = require_permission("bots.manage.global")


class WebhookUpdateRequest(BaseModel):
    url: str | None = Field(default=None, max_length=500)

    secret: str | None = Field(default=None, max_length=255)
    update_types: list[str] | None = None


def _known_channel(channel: str) -> str:
    if channel not in CHANNELS:
        raise HTTPException(status_code=404, detail="Неизвестный канал")
    return channel


def _journal(request: Request, channel: str, action: str, summary: str) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=current_user_id(request),
        actor_name=request.headers.get("x-user-name", ""),
        action=action,
        entity_type="webhook",
        summary=summary,
        details_json={"channel": channel},
    )


def _subscriptions(channel: str, remote: Any) -> list[dict[str, Any]]:
    """Приводит разные ответы MAX и Telegram к одному контракту админки."""
    if channel == "telegram":
        if not isinstance(remote, dict) or not remote.get("url"):
            return []
        return [
            {
                "url": str(remote["url"]),
                "update_types": list(remote.get("allowed_updates") or []),
                "created_at": None,
                "pending_update_count": int(remote.get("pending_update_count") or 0),
                "last_error": str(remote.get("last_error_message") or ""),
            }
        ]

    if isinstance(remote, dict):
        raw_items = remote.get("subscriptions") or remote.get("items") or []
    elif isinstance(remote, list):
        raw_items = remote
    else:
        raw_items = []
    return [
        {
            "url": str(item.get("url") or ""),
            "update_types": list(item.get("update_types") or []),
            "created_at": item.get("time"),
            "pending_update_count": 0,
            "last_error": "",
        }
        for item in raw_items
        if isinstance(item, dict) and item.get("url")
    ]


@router.get("", dependencies=[Depends(VIEW)])
async def list_webhooks(
    webhooks: WebhookSettings = Depends(get_webhook_settings),
) -> dict[str, Any]:
    return {
        "items": [config.public() for config in webhooks.all()],
        # Непусто — сервис работает, но настройки только читаются (из окружения) и не
        # сохраняются. Отдаётся сразу, чтобы страница сказала об этом до того, как
        # пользователь заполнит форму и нажмёт «Сохранить».
        "storage_error": webhooks.storage_error,
    }


@router.get("/{channel}/remote", dependencies=[Depends(VIEW)])
async def remote_webhook(
    channel: str, service: WebhookAdminService = Depends(get_webhook_admin)
) -> dict[str, Any]:
    _known_channel(channel)
    try:
        remote = await service.remote_state(channel)
        return {
            "channel": channel,
            "remote": remote,
            "subscriptions": _subscriptions(channel, remote),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to read %s webhook state: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.delete("/{channel}/remote", dependencies=[Depends(MANAGE)])
async def delete_remote_webhook(
    channel: str,
    request: Request,
    url: str = Query(default="", max_length=500),
    service: WebhookAdminService = Depends(get_webhook_admin),
) -> dict[str, Any]:
    _known_channel(channel)
    try:
        await service.delete_remote(channel, url)
        remote = await service.remote_state(channel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to delete %s remote webhook %s: %s", channel, url, exc)
        raise HTTPException(status_code=502, detail=str(exc))
    _journal(
        request,
        channel,
        "webhook_subscription_deleted",
        f"Удалена подписка вебхука ({channel}): {url}",
    )
    return {
        "channel": channel,
        "remote": remote,
        "subscriptions": _subscriptions(channel, remote),
    }


@router.put("/{channel}", dependencies=[Depends(MANAGE)])
async def update_webhook(
    channel: str,
    body: WebhookUpdateRequest,
    request: Request,
    service: WebhookAdminService = Depends(get_webhook_admin),
) -> dict[str, Any]:
    _known_channel(channel)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Нечего сохранять")
    try:
        config = await service.save(
            channel, changes, updated_by=current_user_id(request)
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    _journal(
        request, channel, "webhook_updated", f"Изменены настройки вебхука ({channel})"
    )
    return config.public()


@router.post("/{channel}/register", dependencies=[Depends(MANAGE)])
async def register_webhook(
    channel: str,
    request: Request,
    service: WebhookAdminService = Depends(get_webhook_admin),
) -> dict[str, Any]:
    _known_channel(channel)
    try:
        config = await service.register(channel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to register %s webhook: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))
    _journal(
        request,
        channel,
        "webhook_registered",
        f"Зарегистрирован вебхук ({channel}): {config.url}",
    )
    return config.public()


@router.delete("/{channel}", dependencies=[Depends(MANAGE)])
async def delete_webhook(
    channel: str,
    request: Request,
    service: WebhookAdminService = Depends(get_webhook_admin),
) -> dict[str, Any]:
    _known_channel(channel)
    try:
        config = await service.unregister(channel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to delete %s webhook: %s", channel, exc)
        raise HTTPException(status_code=502, detail=str(exc))
    _journal(request, channel, "webhook_deleted", f"Удалён вебхук ({channel})")
    return config.public()
