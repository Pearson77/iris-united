from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

# Статусы участия бота в беседе, как их называет MAX. Наружу отдаётся именно это
# значение: sender-service хранит его как есть, чтобы по журналу было видно, что
# именно ответил мессенджер, а не наша интерпретация.
CHAT_STATUS_ACTIVE = "active"


def _text(value: Any) -> str:
    return str(value) if value not in (None, "") else ""


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.lstrip("-").isdigit():
        return int(value)
    return None


def _timestamp_to_iso(value: Any) -> str | None:
    """MAX отдаёт `last_event_time` в миллисекундах эпохи."""
    millis = _int_or_none(value)
    if millis is None:
        return None
    return datetime.fromtimestamp(millis / 1000, tz=UTC).isoformat()


def normalize_chat(raw: dict[str, Any]) -> dict[str, Any]:
    """Приводит объект беседы MAX к контракту bot-service.

    Специфика мессенджера не должна протекать в sender-service: тот хранит чат как
    доменную сущность и не обязан знать, что счётчик участников у MAX называется
    `participants_count`, а время события приходит миллисекундами. Если MAX
    переименует поле, правится только этот файл.
    """
    chat_id = raw.get("chat_id")
    return {
        "chat_id": _text(chat_id),
        "type": _text(raw.get("type")),
        "status": _text(raw.get("status")),
        "title": _text(raw.get("title")),
        "link": _text(raw.get("link")),
        "description": _text(raw.get("description")),
        "participants_count": _int_or_none(raw.get("participants_count")),
        "owner_id": _int_or_none(raw.get("owner_id")),
        "last_event_at": _timestamp_to_iso(raw.get("last_event_time")),
        "is_public": bool(raw.get("is_public")),
    }


__all__ = ["CHAT_STATUS_ACTIVE", "normalize_chat"]
