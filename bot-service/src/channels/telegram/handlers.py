
from __future__ import annotations

import logging
from typing import Any

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from src.app_logger import get_app_logger
from src.channels import CHANNEL_TELEGRAM
from src.channels.telegram.callback_ids import encode as encode_callback_id
from src.config import Settings
from src.routing import InternalRouter

logger = logging.getLogger(__name__)


_LOG_TEXT_LIMIT = 4000


# Команды бота, которые ведёт sender-service. `/start` обрабатывается отдельным
# хендлером aiogram, `/report` — команда MAX и сюда не входит. `/admin-help`
# сохранён как совместимый псевдоним основной команды `/admin_help`.
SENDER_COMMANDS = frozenset({"/help", "/admin-help", "/admin_help", "/statistics", "/initiative"})


def command_word(text: str) -> str:
    """Первое слово команды без упоминания бота: `/help@iris_bot` → `/help`."""
    word = text.split(maxsplit=1)[0] if text else ""
    return word.split("@", 1)[0].lower()


def start_payload(text: str) -> str:
    """Аргумент `/start` — токен из ссылки `https://t.me/<бот>?start=<токен>`.

    Telegram кладёт его в текст сообщения вторым словом; открытый без ссылки бот
    присылает голое `/start`, и тогда здесь пусто.
    """
    parts = (text or "").split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def _user_payload(user: Any) -> dict[str, Any]:
    if user is None:
        return {}
    return {
        "user_id": user.id,
        "first_name": user.first_name or "",
        "last_name": user.last_name or "",
        "name": user.full_name or "",
        "username": user.username or "",
    }


def _log_update(
    *,
    update_type: str,
    update_key: str,
    user_id: int | None,
    chat_id: Any,
    text: str,
    raw: dict,
) -> None:
    try:
        get_app_logger().hook(
            update_type=update_type,
            update_key=update_key,
            signature_valid=True,
            user_id=user_id,
            chat_id=str(chat_id or ""),
            text=(text or "")[:_LOG_TEXT_LIMIT],
            raw_json=raw,
            service=CHANNEL_TELEGRAM,
        )
    except Exception:  # noqa: BLE001
        logger.warning("failed to log telegram update", exc_info=True)


def build_router(router_client: InternalRouter, settings: Settings) -> Router:
    router = Router(name="telegram-bot")

    @router.message(CommandStart())
    async def on_start(message: Message) -> None:
        user = _user_payload(message.from_user)
        _log_update(
            update_type="bot_started",
            update_key=f"bot_started_{message.message_id}_{user.get('user_id')}",
            user_id=user.get("user_id"),
            chat_id=message.chat.id,
            text=message.text or "",
            raw={"user": user},
        )

        # group with «введите ваше ФИО»).
        if message.chat.type != "private":
            logger.info(
                "/start ignored outside a private chat: chat=%s", message.chat.id
            )
            return
        await router_client.forward_bot_started(
            user=user, payload=start_payload(message.text or "")
        )
        if settings.auto_register_bot_users:
            await router_client.forward_bot_user(user=user)

    @router.message(F.text.startswith("/"))
    async def on_other_command(message: Message) -> None:
        text = message.text or ""
        command = command_word(text)
        known = command in SENDER_COMMANDS
        _log_update(
            update_type="message_created",
            update_key=f"msg_{message.message_id}",
            user_id=getattr(message.from_user, "id", None),
            chat_id=message.chat.id,
            text=text,
            raw={} if known else {"ignored": True},
        )
        if not known:
            # Выгрузки приёмной кампании живут только в MAX: в Telegram у бота нет
            # ни их аудитории, ни прав на них.
            logger.info("command not mirrored in Telegram: %s", command)
            return
        if message.chat.type != "private":
            logger.info("command %s ignored outside a private chat", command)
            return
        await router_client.forward_sender_command(
            command=text,
            target={"user_id": message.chat.id},
            user_id=getattr(message.from_user, "id", None),
        )

    @router.message(F.text)
    async def on_text(message: Message) -> None:
        is_private = message.chat.type == "private"
        _log_update(
            update_type="message_created",
            update_key=f"msg_{message.message_id}",
            user_id=getattr(message.from_user, "id", None),
            chat_id=message.chat.id,
            text=message.text or "",
            raw={} if is_private else {"ignored": True},
        )

        # Регистрация и опрос — личный разговор. ID Telegram-группы
        # отрицательный; если передать его как `user_id`, sender-service
        # попытается создать личный диалог с некорректным аккаунтом.
        if not is_private:
            logger.info(
                "plain text ignored outside a private chat: chat=%s", message.chat.id
            )
            return

        await router_client.forward_inbound_message(
            target={"user_id": message.chat.id},
            text=message.text or "",
            raw_message={"message_id": message.message_id, "chat_id": message.chat.id},
        )

    @router.callback_query()
    async def on_callback(query: CallbackQuery) -> None:
        source = query.message
        chat_id = getattr(getattr(source, "chat", None), "id", None)
        message_id = getattr(source, "message_id", None)
        payload = query.data or ""
        _log_update(
            update_type="message_callback",
            update_key=f"cb_{query.id}",
            user_id=getattr(query.from_user, "id", None),
            chat_id=chat_id,
            text=payload,
            raw={"payload": payload},
        )
        if query.from_user is None:
            return
        # Сохраняем чат и тему, чтобы временный ответ появился в месте нажатия.
        chat_type = getattr(getattr(source, "chat", None), "type", "")
        await router_client.forward_callback(
            user_id=query.from_user.id,
            payload=payload,
            callback_id=encode_callback_id(query.id, chat_id, message_id),
            actor_name=query.from_user.full_name,
            thread_id=getattr(source, "message_thread_id", None),
            chat_id=(
                str(chat_id) if chat_id is not None and chat_type != "private" else ""
            ),
        )

    return router
