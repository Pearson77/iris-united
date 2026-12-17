
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from src.app_logger import get_app_logger
from src.channels.max.chats import normalize_chat
from src.channels.max.client import MaxApiError
from src.channels.max.parser import (
    CHAT_UPDATE_TYPES,
    get_chat_id,
    get_message_text,
    get_source_chat_id,
    get_target,
)
from src.config import Settings
from src.routing import InternalRouter

logger = logging.getLogger(__name__)


# Команды самого бота: памятка, вызов администратора и отчёты по рассылкам.
# `/start` запускает тот же сценарий `bot_started`, что и кнопка запуска бота.
# Всё остальное, что начинается со слэша, — выгрузки приёмной кампании, и их ведёт
# priem-service. `/admin-help` сохранён как совместимый псевдоним `/admin_help`.
SENDER_COMMANDS = frozenset(
    {"/help", "/admin-help", "/admin_help", "/report", "/statistics", "/initiative"}
)


def command_word(text: str) -> str:
    """Первое слово без упоминания бота: `/help@iris_bot` → `/help`."""
    word = text.split(maxsplit=1)[0] if text else ""
    command = word.split("@", 1)[0].lower()
    return "/start" if command.startswith("/start=") else command


def normalize_start_payload(value: Any) -> str:
    """Извлекает raw payload из вариантов, встречающихся при открытии диплинка.

    Первый запуск MAX документирован как голый `payload`, а повторное открытие
    клиенты могут представить командой или строкой параметра. Во все следующие
    сервисы должен уходить только сам токен.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith(("https://", "http://")):
        values = parse_qs(urlsplit(raw).query).get("start") or []
        raw = values[0] if values else ""
    lowered = raw.lower()
    if lowered.startswith("/start"):
        raw = raw[len("/start") :].lstrip()
        if raw.startswith("@"):
            raw = raw.split(maxsplit=1)[1] if " " in raw else ""
        raw = raw.lstrip("=").strip()
    elif lowered.startswith("start="):
        raw = raw[len("start=") :].strip()
    return unquote(raw).strip()


def command_payload(text: str) -> str:
    """Аргумент команды: у `/start <токен>` — токен одноразовой ссылки."""
    parts = (text or "").split(maxsplit=1)
    if len(parts) > 1:
        return normalize_start_payload(parts[1])
    word = parts[0] if parts else ""
    if word.lower().startswith("/start="):
        return normalize_start_payload(word)
    return ""


def _actor_name(user: dict[str, Any]) -> str:
    name = str(user.get("name") or "").strip()
    if name:
        return name
    parts = [
        str(user.get("first_name") or "").strip(),
        str(user.get("last_name") or "").strip(),
    ]
    joined = " ".join(part for part in parts if part)
    return joined or str(user.get("username") or "")


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.lstrip("-").isdigit():
        return int(value)
    return None


def extract_fields(
    data: dict[str, Any], update_type: str
) -> tuple[int | None, str, str]:
    message = data.get("message") or {}
    callback = data.get("callback") or {}
    user = callback.get("user") or data.get("user") or message.get("sender") or {}
    target = get_target(data)
    chat_id = str(target.get("chat_id") or "")[:64]
    if update_type == "message_callback":
        text = str(callback.get("payload") or "")
    else:
        text = get_message_text(message)
    user_id = _coerce_int(user.get("user_id") or target.get("user_id"))
    return user_id, chat_id, text


async def _journal_user_action(
    action: str,
    *,
    user: dict[str, Any],
    summary: str,
    entity_type: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=user.get("user_id") if isinstance(user.get("user_id"), int) else None,
        actor_name=_actor_name(user),
        action=action,
        entity_type=entity_type,
        summary=summary,
        details_json=details or {},
    )


async def _dispatch_command(
    *,
    text: str,
    target: dict[str, Any],
    sender: dict[str, Any],
    internal_router: InternalRouter,
) -> None:
    command = command_word(text)
    user_id = (
        sender.get("user_id") if isinstance(sender.get("user_id"), int) else None
    )
    if command == "/start":
        # В MAX повторный `/start` приходит как обычное сообщение, а не
        # `bot_started`. Оба события должны входить в одну регистрацию.
        if user_id is not None and target.get("user_id") == user_id:
            await internal_router.forward_bot_started(
                user=sender, payload=command_payload(text)
            )
        else:
            logger.info("/start ignored outside a private chat: %s", target)
        return
    if command in SENDER_COMMANDS:
        if command in {"/statistics", "/initiative"} and (
            user_id is None or target.get("chat_id") or target.get("user_id") != user_id
        ):
            return
        await internal_router.forward_sender_command(
            command=text, target=target, user_id=user_id
        )
        return
    await internal_router.forward_bot_command(command=text, target=target)


async def _fetch_chat(max_client: Any, chat_id: str) -> dict[str, Any] | None:
    """Полный объект беседы для события, которое несёт один идентификатор.

    Недоступный MAX не должен ронять обработку апдейта: sender-service получит
    событие без деталей и дотянет их периодической сверкой.
    """
    if max_client is None or not chat_id:
        return None
    try:
        return normalize_chat(await max_client.get_chat(chat_id))
    except MaxApiError as exc:
        logger.warning("failed to read MAX chat %s: %s", chat_id, exc)
        return None


async def _dispatch_chat_event(
    data: dict[str, Any],
    update_type: str,
    internal_router: InternalRouter,
    max_client: Any,
) -> None:
    chat_id = get_chat_id(data)
    if not chat_id:
        logger.warning("%s without chat_id, dropped", update_type)
        return
    user = data.get("user") or {}
    # Детали беседы дотягиваются только там, где они меняют картину: при добавлении
    # бота чат в системе может ещё не существовать, а при удалении читать беседу уже
    # не у кого -- бота из неё выкинули.
    chat = (
        await _fetch_chat(max_client, chat_id)
        if update_type in ("bot_added", "user_added", "user_removed")
        else None
    )
    await internal_router.forward_chat_event(
        event=update_type,
        chat_id=chat_id,
        chat=chat,
        user=user,
        title=str(data.get("title") or ""),
    )
    if update_type in ("bot_added", "bot_removed"):
        await _journal_user_action(
            update_type,
            user=user,
            entity_type="chat",
            summary=(
                "Бота добавили в беседу"
                if update_type == "bot_added"
                else "Бота удалили из беседы"
            ),
            details={"chat_id": chat_id},
        )


async def _mini_app_menu(client, settings: Settings, user_id: int) -> None:
    username = settings.max_bot_username.strip().lstrip("@")
    if not username or client is None:
        return
    keyboard = [
        [{"type": "open_app", "web_app": username, "text": title, "payload": section}]
        for title, section in (("Инициативный студент", "proactive"), ("Заявки", "requests"))
    ]
    try:
        await client.send_message({"user_id": user_id}, "Выберите раздел ИРИС", keyboard=keyboard)
    except MaxApiError:
        logger.warning("Не удалось отправить меню мини-приложения MAX", exc_info=True)


async def dispatch(
    data: dict[str, Any],
    internal_router: InternalRouter,
    settings: Settings,
    max_client: Any = None,
) -> None:
    update_type = data.get("update_type", "")

    # A signed group message also recovers chats whose bot_added event was lost.
    if update_type in ("message_created", "message_callback"):
        source_chat_id = get_source_chat_id(data)
        if source_chat_id:
            await internal_router.forward_chat_event(event="chat_seen", chat_id=source_chat_id)

    # Публичное имя MAX — отдельный снимок, а не источник официального ФИО.
    identity_user: dict[str, Any] = {}
    if update_type == "message_callback":
        identity_user = (data.get("callback") or {}).get("user") or {}
    elif update_type == "bot_started":
        identity_user = data.get("user") or {}
    elif update_type == "message_created":
        identity_user = (data.get("message") or {}).get("sender") or {}
    if identity_user:
        await internal_router.forward_messenger_identity(user=identity_user)

    if update_type == "message_callback":
        callback = data.get("callback") or {}
        payload = callback.get("payload", "")
        callback_id = callback.get("callback_id", "")
        user = callback.get("user") or {}
        user_id = user.get("user_id")
        # Ответ возвращается в эту беседу; удаляются только новые ответы бота.
        chat_id = get_source_chat_id(data)
        if payload and user_id:
            await internal_router.forward_callback(
                user_id=int(user_id),
                payload=payload,
                callback_id=callback_id,
                actor_name=str(user.get("name") or " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()),
                chat_id=chat_id,
            )
            await _journal_user_action(
                "click",
                user=user,
                entity_type="broadcast_button",
                summary=str(payload),
                details={"chat_id": chat_id} if chat_id else {},
            )
        else:
            logger.warning("message_callback missing payload or user_id")

    elif update_type == "bot_started":
        user = data.get("user") or {}
        # MAX кладёт start payload ссылки прямо в апдейт запуска — в отличие от
        # Telegram, где он приходит текстом сообщения `/start <токен>`.
        payload = normalize_start_payload(data.get("payload"))

        await internal_router.forward_bot_started(user=user, payload=payload)

        if not payload and user.get("user_id"):
            await _mini_app_menu(max_client, settings, user["user_id"])
        if settings.auto_register_bot_users:
            await internal_router.forward_bot_user(user=user)
        await _journal_user_action(
            "bot_started", user=user, summary="Пользователь запустил бота"
        )

    elif update_type == "message_created":
        message = data.get("message") or {}
        text = str((message.get("body") or {}).get("text") or "").strip()
        target = get_target(data)
        sender = message.get("sender") or {}
        if text.startswith("/"):
            command = command_word(text)
            private = sender.get("user_id") and target.get("user_id") == sender["user_id"]
            if command == "/app":
                if private:
                    await _mini_app_menu(max_client, settings, sender["user_id"])
                return
            await _dispatch_command(
                text=text,
                target=target,
                sender=sender,
                internal_router=internal_router,
            )
            if private and (command == "/help" or (command == "/start" and not command_payload(text))):
                await _mini_app_menu(max_client, settings, sender["user_id"])
            await _journal_user_action("command", user=sender, summary=text)
        else:
            await internal_router.forward_inbound_message(
                target=target, text=text, raw_message=message
            )
            if text:
                await _journal_user_action("message", user=sender, summary=text)

    elif update_type in CHAT_UPDATE_TYPES:
        await _dispatch_chat_event(data, update_type, internal_router, max_client)
