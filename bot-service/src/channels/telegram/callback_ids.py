
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CallbackRef:
    query_id: str
    chat_id: int | None
    message_id: int | None


def encode(query_id: str, chat_id: int | None, message_id: int | None) -> str:
    return f"{query_id}:{chat_id if chat_id is not None else ''}:{message_id if message_id is not None else ''}"


def decode(callback_id: str) -> CallbackRef:
    parts = (callback_id or "").split(":")
    query_id = parts[0] if parts else ""

    def _as_int(index: int) -> int | None:
        if len(parts) <= index or not parts[index]:
            return None
        try:
            return int(parts[index])
        except ValueError:
            return None

    return CallbackRef(query_id=query_id, chat_id=_as_int(1), message_id=_as_int(2))
