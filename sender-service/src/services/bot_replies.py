"""Общая механика ответов бота в личной переписке.

Регистрация, опрос поступивших и вызов администратора — разные сценарии, но
разговаривают они одинаково: шлют сообщение в мессенджер, зеркалят его в ленту
диалога на сайте и отвечают на нажатую кнопку. Здесь эта механика лежит один раз,
чтобы каждый сценарий занимался своим сценарием.

Ошибка мессенджера сценарий не роняет: она логируется и превращается в `False` —
человеку в худшем случае не дошла одна реплика, и это не повод терять состояние
разговора.
"""

from __future__ import annotations

import logging
from typing import Any

from src.bot.keyboards import inline_keyboard
from src.services.channels import CHANNEL_MAX

logger = logging.getLogger(__name__)


class BotReplier:
    def __init__(
        self,
        client: Any,
        channel: str = CHANNEL_MAX,
        dialog_service: Any | None = None,
    ) -> None:
        self.client = client
        self.channel = channel
        # Реплики бота тоже видны человеку в мессенджере, поэтому попадают в ленту
        # диалога -- иначе история на сайте расходится с настоящей.
        self.dialog_service = dialog_service

    async def send(
        self, target: dict[str, Any], text: str, keyboard: list[Any] | None = None
    ) -> bool:
        try:
            await self.client.send_message(target, text, keyboard=keyboard)
            await self._mirror_reply(target, text)
            return True
        except Exception:  # noqa: BLE001
            logger.warning(
                "bot reply failed: channel=%s target=%s",
                self.channel,
                target,
                exc_info=True,
            )
            return False

    async def _mirror_reply(self, target: dict[str, Any], text: str) -> None:
        """Пишет ответ бота в ленту диалога, не мешая самому сценарию."""
        user_id = target.get("user_id")
        if self.dialog_service is None or not isinstance(user_id, int):
            return
        try:
            await self.dialog_service.record_bot_reply(
                channel=self.channel, user_id=int(user_id), text=text
            )
        except Exception:  # noqa: BLE001
            logger.warning("bot reply not mirrored into the dialog", exc_info=True)

    async def _answer(
        self,
        callback_id: str | None,
        *,
        notification: str | None = None,
        message: dict[str, Any] | None = None,
    ) -> bool:
        try:
            await self.client.answer_callback(
                callback_id, notification=notification, message=message
            )
            return True
        except Exception:  # noqa: BLE001
            logger.warning(
                "callback answer failed: channel=%s", self.channel, exc_info=True
            )
            return False

    @staticmethod
    def _replace_and_clear_keyboard(text: str) -> dict[str, Any]:
        return {"text": text, "attachments": []}

    def _replace_with_keyboard(
        self, text: str, rows: list[list[dict[str, Any]]]
    ) -> dict[str, Any]:
        """Тело сообщения для перерисовки вместе с клавиатурой.

        Каналы читают её из разных полей: MAX — из `attachments` собственного тела
        сообщения, Telegram-плечо bot-service — из `keyboard`. Разложить по обоим и
        понадеяться, что лишнее проигнорируют, нельзя: MAX на незнакомое поле отвечает
        ошибкой, поэтому поле выбирается по каналу.
        """
        keyboard = inline_keyboard(rows)
        if self.channel == CHANNEL_MAX:
            return {"text": text, "attachments": keyboard}
        return {"text": text, "keyboard": keyboard}
