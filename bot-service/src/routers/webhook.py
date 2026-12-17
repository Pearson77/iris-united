
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from src.app_logger import get_app_logger
from src.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.channels.max.client import MaxClient
from src.channels.max.handlers import dispatch as dispatch_max
from src.channels.max.handlers import extract_fields
from src.channels.max.parser import build_update_key
from src.channels.telegram.dispatcher import feed_update
from src.config import Settings, get_settings
from src.dependencies import get_max_client, get_max_router, get_webhook_settings
from src.routing import InternalRouter
from src.services.webhook_service import WebhookSettings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["webhook"])


MAX_SECRET_HEADER = "X-Max-Bot-Api-Secret"
TELEGRAM_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


def _log_webhook(
    channel: str,
    data: dict[str, Any],
    update_type: str,
    update_key: str,
    signature_valid: bool,
) -> None:
    user_id, chat_id, text = (None, "", "")
    if channel == CHANNEL_MAX:
        user_id, chat_id, text = extract_fields(data or {}, update_type)
    get_app_logger().hook(
        update_type=update_type,
        update_key=update_key,
        signature_valid=signature_valid,
        user_id=user_id,
        chat_id=chat_id,
        text=text or "",
        raw_json=data or {},
        service="" if channel == CHANNEL_MAX else channel,
    )


def _reject(channel: str, update_type: str, update_key: str) -> HTTPException:
    logger.warning(
        "rejected %s webhook with invalid signature: type=%s key=%s",
        channel,
        update_type,
        update_key,
    )

    get_app_logger().action(
        actor_type="system",
        actor_id=None,
        actor_name=f"{channel}-webhook",
        action="webhook_rejected",
        entity_type="webhook",
        summary=f"Отклонён webhook с неверной подписью: {update_type or 'unknown'}",
        details_json={
            "channel": channel,
            "update_type": update_type,
            "update_key": update_key,
        },
        service="" if channel == CHANNEL_MAX else channel,
    )
    return HTTPException(status_code=403, detail="invalid signature")


async def _read_json(request: Request, *, max_body_bytes: int) -> dict[str, Any]:
    declared_length = request.headers.get("content-length")
    if declared_length:
        try:
            if int(declared_length) > max_body_bytes:
                raise HTTPException(status_code=413, detail="webhook payload too large")
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid content length")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > max_body_bytes:
            raise HTTPException(status_code=413, detail="webhook payload too large")
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="invalid webhook JSON")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="webhook JSON must be an object")
    return data


@router.post("/webhook")
@router.post("/webhook/max")
async def max_webhook(
    request: Request,
    settings: Settings = Depends(get_settings),
    internal_router: InternalRouter = Depends(get_max_router),
    webhooks: WebhookSettings = Depends(get_webhook_settings),
    max_client: MaxClient = Depends(get_max_client),
):
    """Обрабатывает входящее событие MAX."""
    signature_valid = webhooks.signature_ok(
        CHANNEL_MAX, request.headers.get(MAX_SECRET_HEADER)
    )

    data = await _read_json(request, max_body_bytes=settings.webhook_max_body_bytes)
    update_type = data.get("update_type", "")
    update_key = build_update_key(data) if data else ""

    _log_webhook(CHANNEL_MAX, data, update_type, update_key, signature_valid)

    if not signature_valid:
        raise _reject(CHANNEL_MAX, update_type, update_key)
    if not webhooks.accepts(CHANNEL_MAX):
        logger.info(
            "MAX webhook disabled in settings, dropping update: type=%s", update_type
        )
        return {"status": "ok"}

    logger.info("webhook received: type=%s key=%s", update_type, update_key)
    await dispatch_max(data, internal_router, settings, max_client)
    return {"status": "ok"}


@router.post("/webhook/telegram")
async def telegram_webhook(
    request: Request,
    webhooks: WebhookSettings = Depends(get_webhook_settings),
    settings: Settings = Depends(get_settings),
):
    """Обрабатывает входящее событие Telegram."""
    signature_valid = webhooks.signature_ok(
        CHANNEL_TELEGRAM, request.headers.get(TELEGRAM_SECRET_HEADER)
    )
    data = await _read_json(request, max_body_bytes=settings.webhook_max_body_bytes)
    update_key = f"tg_{data.get('update_id', '')}"

    if not signature_valid:
        _log_webhook(CHANNEL_TELEGRAM, data, "unknown", update_key, False)
        raise _reject(CHANNEL_TELEGRAM, "unknown", update_key)
    if not webhooks.accepts(CHANNEL_TELEGRAM):
        logger.info("Telegram webhook disabled in settings, dropping %s", update_key)
        return {"status": "ok"}

    client = request.app.state.telegram_client
    if not client.configured:
        logger.warning("Telegram update dropped: TELEGRAM_BOT_TOKEN is not set")
        return {"status": "ok"}

    logger.info("telegram update received: %s", update_key)
    try:
        await feed_update(client.bot, request.app.state.telegram_dispatcher, data)
    except Exception:  # noqa: BLE001
        logger.exception("failed to handle telegram update %s", update_key)
    return {"status": "ok"}
