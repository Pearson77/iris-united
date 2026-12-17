"""Преобразование событий RabbitMQ в модели аудита и хуков."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.config import get_settings
from src.db.models import ActionLog, WebhookEvent


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.lstrip("-").isdigit():
        return int(value)
    return None


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def row_from_message(
    routing_key: str, data: dict[str, Any]
) -> ActionLog | WebhookEvent | None:
    """Преобразует сообщение с известным routing key в ORM-модель."""
    settings = get_settings()
    data = data or {}
    if routing_key == settings.rabbitmq_routing_key_actions:
        return ActionLog(
            created_at=_parse_dt(data.get("created_at")),
            service=str(data.get("service") or "")[:32],
            actor_type=str(data.get("actor_type") or "")[:32],
            actor_id=_as_int(data.get("actor_id")),
            actor_name=str(data.get("actor_name") or "")[:255],
            action=str(data.get("action") or "")[:120],
            entity_type=str(data.get("entity_type") or "")[:120],
            entity_id=_as_int(data.get("entity_id")),
            summary=str(data.get("summary") or ""),
            details_json=_as_dict(data.get("details_json")),
        )
    if routing_key == settings.rabbitmq_routing_key_hooks:
        return WebhookEvent(
            received_at=_parse_dt(data.get("received_at")),
            service=str(data.get("service") or "")[:32],
            update_type=str(data.get("update_type") or "")[:64],
            update_key=str(data.get("update_key") or "")[:255],
            signature_valid=bool(data.get("signature_valid", True)),
            user_id=_as_int(data.get("user_id")),
            chat_id=str(data.get("chat_id") or "")[:64],
            text=str(data.get("text") or ""),
            raw_json=_as_dict(data.get("raw_json")),
        )
    return None
