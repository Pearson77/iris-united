"""Личные уведомления администраторам в мессенджер.

Администратор — профиль с ролью `admin` в users-service; их личные идентификаторы
резолвятся тем же механизмом аудитории, что и адресаты рассылок.

Вынесено из `/admin_help`, потому что поводов писать администратору стало несколько:
вызов в переписке и новая заявка на регистрацию. Правило у всех одно — событие уже
сохранено, и недоставленное уведомление не должно ронять то, что его вызвало: потерять
обращение хуже, чем не доставить сообщение.
"""

from __future__ import annotations

import logging
from typing import Any

from src.services.channels import ChannelRegistry
from src.services.personal_notifier import notify_recipient

logger = logging.getLogger(__name__)


ADMIN_ROLE_CODE = "admin"


async def notify_admins(
    users_client: Any, channels: ChannelRegistry, text: str, *, context: str = ""
) -> int:
    """Пишет администраторам и возвращает число доставленных сообщений."""
    try:
        resolved = await users_client.resolve_audience(
            [{"type": "role", "codes": [ADMIN_ROLE_CODE]}], system_context=True
        )
    except Exception:  # noqa: BLE001
        logger.warning("admin audience lookup failed", exc_info=True)
        return 0

    delivered = 0
    for recipient in resolved.get("recipients", []):
        if await notify_recipient(channels, recipient, text) is not None:
            delivered += 1
    if not delivered:
        logger.warning(
            "no administrator was reachable for a notification: %s",
            context or "(без контекста)",
        )
    return delivered
