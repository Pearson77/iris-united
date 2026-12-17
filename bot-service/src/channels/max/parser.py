from __future__ import annotations

import hashlib
import json
from typing import Any


def safe_json(value: Any) -> str:
    """Безопасно преобразует значение в JSON."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def get_message_text(message: dict[str, Any]) -> str:
    return str((message.get("body") or {}).get("text") or "")


def get_target(update: dict[str, Any]) -> dict[str, Any]:
    callback_user = (update.get("callback") or {}).get("user") or {}
    if callback_user.get("user_id"):
        return {"user_id": callback_user["user_id"]}

    message = update.get("message") or {}
    recipient = message.get("recipient") or {}
    sender = message.get("sender") or update.get("user") or {}
    if recipient.get("chat_id") and recipient.get("chat_type") != "dialog":
        return {"chat_id": recipient["chat_id"]}
    if sender.get("user_id") and not sender.get("is_bot"):
        return {"user_id": sender["user_id"]}
    if recipient.get("user_id"):
        return {"user_id": recipient["user_id"]}
    if sender.get("user_id"):
        return {"user_id": sender["user_id"]}
    return {}


def get_source_chat_id(update: dict[str, Any]) -> str:
    """Беседа, в которой лежит сообщение апдейта; для личной переписки — пусто.

    Личный диалог MAX тоже несёт `chat_id`, поэтому одного идентификатора мало:
    беседу от переписки один на один отличает только `chat_type` (`dialog` против
    `chat`). Беседой считается только явно названная беседой: `chat_type` в
    апдейте обязателен, и если его вдруг не окажется, лучше ответить как в личной
    переписке, чем промолчать в диалоге, приняв его за беседу.
    """
    recipient = (update.get("message") or {}).get("recipient") or {}
    chat_id = recipient.get("chat_id")
    chat_type = str(recipient.get("chat_type") or "")
    if chat_id in (None, "") or chat_type in ("", "dialog"):
        return ""
    return str(chat_id)


# События беседы: приходят с `chat_id` на верхнем уровне апдейта, без `message`.
CHAT_UPDATE_TYPES = frozenset(
    {
        "bot_added",
        "bot_removed",
        "chat_title_changed",
        "user_added",
        "user_removed",
    }
)


def get_chat_id(update: dict[str, Any]) -> str:
    """Идентификатор беседы из события чата."""
    chat_id = update.get("chat_id")
    if chat_id in (None, ""):
        return ""
    return str(chat_id)


def build_update_key(update: dict[str, Any]) -> str:
    update_type = update.get("update_type")
    if update_type == "message_created":
        body = (update.get("message") or {}).get("body") or {}
        if body.get("mid"):
            return f"msg_{body['mid']}"
        if body.get("seq"):
            return f"msgseq_{body['seq']}"
    if update_type == "message_callback":
        callback = update.get("callback") or {}
        message_body = (update.get("message") or {}).get("body") or {}
        user_id = (callback.get("user") or {}).get("user_id", "")
        return f"cb_{user_id}_{callback.get('timestamp', '')}_{callback.get('payload', '')}_{message_body.get('mid', '')}"
    if update_type == "bot_started":
        user_id = (update.get("user") or {}).get("user_id", "")
        return f"bot_started_{update.get('timestamp', '')}_{user_id}"
    if update_type in CHAT_UPDATE_TYPES:
        user_id = (update.get("user") or {}).get("user_id", "")
        return (
            f"chat_{get_chat_id(update)}_{update_type}_"
            f"{update.get('timestamp', '')}_{user_id}"
        )
    return f"upd_{sha256_short(safe_json(update))}"


def sha256_short(value: Any) -> str:
    """Возвращает сокращённый SHA-256 хеш."""
    return hashlib.sha256(safe_json(value).encode("utf-8")).hexdigest()[:40]
