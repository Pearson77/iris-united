"""Сообщает sender-service об изменении владельца аккаунта мессенджера."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from src.config import Settings

logger = logging.getLogger(__name__)


async def notify_dialog_binding_changes(
    settings: Settings,
    *,
    profile_id: int,
    full_name: str,
    changes: list[dict[str, Any]],
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Передаёт уже зафиксированные привязки, не откатывая их при сбое соседа."""
    base_url = settings.sender_service_internal_url.rstrip("/")
    if not base_url or not changes:
        return False
    http = client or httpx.AsyncClient(timeout=3.0)
    try:
        response = await http.post(
            f"{base_url}/internal/dialog-bindings/changed",
            json={
                "profile_id": profile_id,
                "full_name": full_name,
                "changes": changes,
            },
            headers={"X-Internal-Token": settings.internal_service_token},
        )
        response.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        # users-service остаётся владельцем привязки. Временный отказ sender не
        # должен превращать успешное изменение профиля в ошибку администратора:
        # диалог всё равно догонится по следующему входящему сообщению/открытию.
        logger.warning(
            "sender-service dialog binding notification failed for profile=%s: %s",
            profile_id,
            exc,
        )
        return False
    finally:
        if client is None:
            await http.aclose()
