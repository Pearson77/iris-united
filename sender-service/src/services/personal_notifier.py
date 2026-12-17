"""Личное уведомление одному человеку в тот мессенджер, где он зарегистрирован.

Общая часть для уведомлений администраторам (`admin_notifier`) и для уведомлений,
которые просят другие сервисы: например, автору заявки о смене её статуса. Профиль
резолвится тем же механизмом аудитории, что и адресаты рассылок, поэтому sender не
знает, где у users-service лежат идентификаторы мессенджеров.
"""

from __future__ import annotations

import logging
from typing import Any

from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM, ChannelRegistry

logger = logging.getLogger(__name__)


TARGET_PERSON = "person"

CHANNEL_ID_FIELD = {
    CHANNEL_MAX: "max_user_id",
    CHANNEL_TELEGRAM: "telegram_user_id",
}


async def notify_recipient(
    channels: ChannelRegistry, recipient: dict[str, Any], text: str
) -> str | None:
    """Пишет адресату и возвращает канал, куда сообщение ушло, или None."""
    for name, field in CHANNEL_ID_FIELD.items():
        target_id = recipient.get(field)
        if not isinstance(target_id, int) or not channels.has(name):
            continue
        try:
            await channels.get(name).client.send_message(
                {"user_id": int(target_id)}, text
            )
            # Одного мессенджера достаточно: два одинаковых уведомления одному
            # человеку — это шум, а не надёжность.
            return name
        except Exception:  # noqa: BLE001
            logger.warning(
                "personal notification failed: channel=%s profile_id=%s",
                name,
                recipient.get("profile_id"),
                exc_info=True,
            )
    return None


async def notify_profile(
    users_client: Any, channels: ChannelRegistry, profile_id: int, text: str
) -> str | None:
    """Пишет человеку по id профиля; None — не нашли, не привязан или не дошло."""
    try:
        resolved = await users_client.resolve_audience(
            [{"type": TARGET_PERSON, "ids": [profile_id]}], system_context=True
        )
    except Exception:  # noqa: BLE001
        logger.warning("profile lookup failed: profile_id=%s", profile_id, exc_info=True)
        return None
    for recipient in resolved.get("recipients", []):
        if recipient.get("profile_id") not in (None, profile_id):
            continue
        channel = await notify_recipient(channels, recipient, text)
        if channel is not None:
            return channel
    logger.info("profile is not reachable in any messenger: profile_id=%s", profile_id)
    return None
