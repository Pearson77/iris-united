from __future__ import annotations

import asyncio
import logging
import socket
from typing import Any

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile

from src.channels.telegram.callback_ids import decode as decode_callback_id
from src.channels.telegram.html_sanitizer import sanitize, to_plain_text
from src.channels.telegram.keyboard import build_markup, should_clear_markup
from src.channels.telegram.rate_limit import RateLimiter
from src.config import Settings

logger = logging.getLogger(__name__)


MESSAGE_LIMIT = 4096
CAPTION_LIMIT = 1024


_MEDIA_KINDS = {
    "image": "photo",
    "photo": "photo",
    "video": "video",
    "file": "document",
}


class TelegramApiError(RuntimeError):
    pass


_IP_FAMILIES = {
    "ipv4": socket.AF_INET,
    "v4": socket.AF_INET,
    "ipv6": socket.AF_INET6,
    "v6": socket.AF_INET6,
}


def _build_session(settings: Settings) -> AiohttpSession:
    kwargs: dict[str, Any] = {"timeout": settings.telegram_api_timeout_seconds}
    if settings.telegram_api_proxy:
        kwargs["proxy"] = settings.telegram_api_proxy
    if settings.telegram_api_base:
        kwargs["api"] = TelegramAPIServer.from_base(
            settings.telegram_api_base.rstrip("/")
        )
    session = AiohttpSession(**kwargs)

    family = _IP_FAMILIES.get(settings.telegram_api_ip_family.strip().lower())
    if family is not None:
        session._connector_init["family"] = family
    return session


def split_text(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Делит текст на фрагменты допустимого размера."""
    if not text:
        return [""]
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = window.rfind("\n")
        if cut <= 0:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        chunks.append(remaining[:cut])
        remaining = remaining[cut:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


def _first_attachment(
    attachments: list[dict[str, Any]] | None,
) -> tuple[str, str] | None:
    for attachment in attachments or []:
        if not isinstance(attachment, dict):
            continue
        kind = _MEDIA_KINDS.get(str(attachment.get("type") or ""))
        payload = attachment.get("payload") or {}
        file_id = payload.get("file_id") if isinstance(payload, dict) else None
        if kind and file_id:
            return kind, str(file_id)
    return None


class TelegramClient:

    def __init__(
        self, bot: Bot | None, *, rate_limiter: RateLimiter | None = None
    ) -> None:
        self.bot = bot
        self.rate_limiter = rate_limiter or RateLimiter(25.0)

    @classmethod
    def from_settings(cls, settings: Settings) -> "TelegramClient":
        bot = (
            Bot(
                token=settings.telegram_bot_token,
                session=_build_session(settings),
                default=DefaultBotProperties(parse_mode=ParseMode.HTML),
            )
            if settings.telegram_bot_token
            else None
        )
        return cls(
            bot, rate_limiter=RateLimiter(settings.telegram_max_messages_per_second)
        )

    @property
    def configured(self) -> bool:
        return self.bot is not None

    async def close(self) -> None:
        if self.bot is not None:
            await self.bot.session.close()

    def _require_bot(self) -> Bot:
        if self.bot is None:
            raise TelegramApiError("TELEGRAM_BOT_TOKEN is not configured")
        return self.bot

    @staticmethod
    def _chat_id(target: dict[str, Any]) -> int | str:
        for key in ("chat_id", "user_id"):
            value = target.get(key)
            if value not in (None, ""):
                return int(value) if str(value).lstrip("-").isdigit() else str(value)
        raise TelegramApiError("target must carry a user_id or chat_id")

    async def _call(self, method, /, **kwargs):
        retries, waited, plain_fallback = 0, 0.0, False
        while True:
            await self.rate_limiter.acquire()
            try:
                return await method(**kwargs)
            except TelegramRetryAfter as exc:
                delay = max(1.0, float(getattr(exc, "retry_after", 1) or 1))
                if retries >= 3 or not 0 < delay <= 60 or waited + delay > 60:
                    raise
                retries += 1
                waited += delay
                logger.warning("Telegram asked to retry the current operation after %ss", delay)
                await asyncio.sleep(delay)
            except TelegramBadRequest as exc:
                if plain_fallback or "can't parse entities" not in str(exc).lower():
                    raise
                logger.warning("Telegram rejected HTML; retrying the current operation as plain text")
                kwargs = dict(kwargs)
                for field in ("text", "caption"):
                    if kwargs.get(field):
                        kwargs[field] = to_plain_text(kwargs[field])
                kwargs["parse_mode"] = None
                plain_fallback = True

    # -- sending ------------------------------------------------------------------------

    async def send_long_message(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        bot = self._require_bot()
        chat_id = self._chat_id(target)
        body = sanitize(text)
        markup = build_markup(keyboard)
        media = _first_attachment(attachments)

        responses: list[dict[str, Any]] = []
        if media is not None:
            kind, file_id = media

            caption = body if len(body) <= CAPTION_LIMIT else ""
            message = await self._send_media(
                bot,
                chat_id,
                kind,
                file_id,
                caption=caption,
                markup=markup if caption else None,
            )
            responses.append(_as_response(message))
            if caption:
                return responses
            markup_for_text = markup
        else:
            markup_for_text = markup

        chunks = split_text(body) if body else []
        for index, chunk in enumerate(chunks):
            if not chunk.strip():
                continue
            message = await self._call(
                bot.send_message,
                chat_id=chat_id,
                text=chunk,
                reply_markup=markup_for_text if index == len(chunks) - 1 else None,
                disable_web_page_preview=False,
                **({"message_thread_id": target["message_thread_id"]} if target.get("message_thread_id") is not None else {}),
            )
            responses.append(_as_response(message))
        if not responses:
            raise TelegramApiError(
                "nothing to send: both text and attachments are empty"
            )
        return responses

    async def send_with_attachment_retry(
        self,
        target: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        return await self.send_long_message(
            target, text, attachments=attachments, keyboard=keyboard
        )

    async def send_with_file(
        self,
        target: dict[str, Any],
        text: str,
        *,
        attachment_type: str,
        filename: str,
        content: bytes,
        content_type: str | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        bot = self._require_bot()
        chat_id = self._chat_id(target)
        kind = _MEDIA_KINDS.get(attachment_type, "document")
        body = sanitize(text)
        markup = build_markup(keyboard)
        caption = body if len(body) <= CAPTION_LIMIT else ""
        upload = BufferedInputFile(content, filename=filename or "file")

        message = await self._send_media(
            bot,
            chat_id,
            kind,
            upload,
            caption=caption,
            markup=markup if caption else None,
        )
        responses = [_as_response(message)]
        if not caption and body:
            chunks = split_text(body)
            for index, chunk in enumerate(chunks):
                if not chunk.strip():
                    continue
                extra = await self._call(
                    bot.send_message,
                    chat_id=chat_id,
                    text=chunk,
                    reply_markup=markup if index == len(chunks) - 1 else None,
                )
                responses.append(_as_response(extra))
        return {"responses": responses, "file_id": _extract_file_id(message)}

    async def _send_media(
        self, bot: Bot, chat_id, kind: str, file, *, caption: str, markup
    ):
        common = {
            "chat_id": chat_id,
            "caption": caption or None,
            "reply_markup": markup,
        }
        if kind == "photo":
            return await self._call(bot.send_photo, photo=file, **common)
        if kind == "video":
            return await self._call(bot.send_video, video=file, **common)
        return await self._call(bot.send_document, document=file, **common)

    async def edit_message(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> dict[str, Any]:
        bot = self._require_bot()
        body = sanitize(text)
        markup = None if should_clear_markup(attachments) else build_markup(keyboard)
        try:
            message = await self._call(
                bot.edit_message_text,
                chat_id=chat_id,
                message_id=int(message_id),
                text=body[:MESSAGE_LIMIT],
                reply_markup=markup,
            )
        except TelegramBadRequest as exc:
            if "no text in the message" not in str(exc).lower():
                raise
            message = await self._call(
                bot.edit_message_caption,
                chat_id=chat_id,
                message_id=int(message_id),
                caption=body[:CAPTION_LIMIT],
                reply_markup=markup,
            )
        return _as_response(message)

    async def delete_message(
        self, chat_id: int | str, message_id: int
    ) -> dict[str, Any]:
        bot = self._require_bot()
        await self._call(
            bot.delete_message, chat_id=chat_id, message_id=int(message_id)
        )
        return {"status": "deleted", "message_id": int(message_id)}

    async def answer_callback(
        self,
        callback_id: str,
        notification: str | None = None,
        message: dict[str, Any] | None = None,
    ) -> None:
        bot = self._require_bot()
        ref = decode_callback_id(callback_id)
        if ref.query_id:
            try:
                await self._call(
                    bot.answer_callback_query,
                    callback_query_id=ref.query_id,
                    text=(notification or None),
                )
            except TelegramBadRequest as exc:
                logger.warning("answer_callback_query failed: %s", exc)
        if message is None or ref.chat_id is None or ref.message_id is None:
            return
        await self.edit_message(
            ref.chat_id,
            ref.message_id,
            str(message.get("text") or ""),
            attachments=message.get("attachments"),
            keyboard=message.get("keyboard"),
        )

    async def set_my_commands(self, commands: list[dict[str, str]]) -> dict[str, Any]:
        from aiogram.types import BotCommand

        bot = self._require_bot()
        await bot.set_my_commands(
            [
                BotCommand(command=c["command"], description=c["description"])
                for c in commands
            ]
        )
        return {"status": "ok", "count": len(commands)}

    async def get_my_profile(self) -> dict[str, Any]:
        bot = self._require_bot()
        me = await bot.get_me()
        name = await bot.get_my_name()
        description = await bot.get_my_description()
        short_description = await bot.get_my_short_description()
        photos = await bot.get_user_profile_photos(me.id, limit=1)
        photo = photos.photos[0][-1] if photos.photos else None
        return {
            "user_id": me.id,
            "username": me.username or "",
            "name": name.name or me.full_name,
            # Telegram хранит два текста: полный показывается в пустом чате, короткий
            # — на странице профиля. В админке это одно поле; при чтении полный текст
            # приоритетнее, а короткий поддерживает профили, заданные через BotFather.
            "description": (
                description.description or short_description.short_description or ""
            ),
            "avatar_url": "",
            "avatar_version": photo.file_unique_id if photo else "",
        }

    async def set_my_profile(
        self, *, name: str, description: str
    ) -> dict[str, Any]:
        bot = self._require_bot()
        current_name = await bot.get_my_name()
        current_description = await bot.get_my_description()
        current_short_description = await bot.get_my_short_description()
        profile_description = description[:120]
        # Telegram может ответить 400 на установку уже заданного значения. Форма
        # отправляет профиль целиком, поэтому меняем только действительно новые поля.
        if current_name.name != name:
            await bot.set_my_name(name=name)
        if current_description.description != description:
            await bot.set_my_description(description=description)
        # setMyDescription меняет текст только в пустом чате. Для видимого описания
        # на странице профиля нужен отдельный setMyShortDescription (лимит 120).
        if current_short_description.short_description != profile_description:
            await bot.set_my_short_description(
                short_description=profile_description
            )
        return await self.get_my_profile()

    async def set_my_profile_photo(
        self, content: bytes, *, filename: str, content_type: str
    ) -> dict[str, Any]:
        from aiogram.types import BufferedInputFile, InputProfilePhotoStatic

        bot = self._require_bot()
        photo = InputProfilePhotoStatic(
            photo=BufferedInputFile(content, filename=filename)
        )
        await bot.set_my_profile_photo(photo=photo)
        return await self.get_my_profile()

    async def remove_my_profile_photo(self) -> dict[str, Any]:
        bot = self._require_bot()
        await bot.remove_my_profile_photo()
        return await self.get_my_profile()

    async def download_my_profile_photo(self) -> bytes | None:
        from io import BytesIO

        bot = self._require_bot()
        me = await bot.get_me()
        photos = await bot.get_user_profile_photos(me.id, limit=1)
        if not photos.photos:
            return None
        file = await bot.get_file(photos.photos[0][-1].file_id)
        if not file.file_path:
            return None
        destination = BytesIO()
        await bot.download_file(file.file_path, destination=destination)
        return destination.getvalue()

    async def get_me(self) -> dict[str, Any]:
        bot = self._require_bot()
        me = await bot.get_me()
        return {"id": me.id, "username": me.username, "full_name": me.full_name}

    # -- webhook ------------------------------------------------------------------------

    async def set_webhook(
        self,
        url: str,
        *,
        secret_token: str = "",
        allowed_updates: list[str] | None = None,
    ) -> dict[str, Any]:
        bot = self._require_bot()
        await bot.set_webhook(
            url=url,
            secret_token=secret_token or None,
            allowed_updates=list(allowed_updates) if allowed_updates else None,
            drop_pending_updates=False,
        )
        return {"status": "ok", "url": url}

    async def delete_webhook(self) -> dict[str, Any]:
        bot = self._require_bot()
        await bot.delete_webhook(drop_pending_updates=False)
        return {"status": "ok"}

    async def get_webhook_info(self) -> dict[str, Any]:
        bot = self._require_bot()
        info = await bot.get_webhook_info()
        return {
            "url": info.url or "",
            "has_custom_certificate": bool(info.has_custom_certificate),
            "pending_update_count": info.pending_update_count,
            "ip_address": info.ip_address or "",
            "last_error_date": info.last_error_date.isoformat()
            if info.last_error_date
            else None,
            "last_error_message": info.last_error_message or "",
            "max_connections": info.max_connections,
            "allowed_updates": list(info.allowed_updates or []),
        }


def _as_response(message: Any) -> dict[str, Any]:
    if message is None:
        return {}
    chat = getattr(message, "chat", None)
    return {
        "message_id": getattr(message, "message_id", None),
        "chat_id": getattr(chat, "id", None),
        "date": str(getattr(message, "date", "") or ""),
    }


def _extract_file_id(message: Any) -> str | None:
    if message is None:
        return None
    photos = getattr(message, "photo", None)
    if photos:
        return getattr(photos[-1], "file_id", None)
    for attr in ("video", "document", "audio", "animation", "voice"):
        media = getattr(message, attr, None)
        if media is not None:
            return getattr(media, "file_id", None)
    return None
