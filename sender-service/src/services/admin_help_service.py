"""Команда `/admin_help`: человек зовёт администратора прямо в переписку.

Из бота выйти некуда — если что-то не работает, единственный доступный человеку ход
это написать. Команда делает три вещи сразу: отвечает ему, помечает переписку красным
в списке на сайте и пишет администраторам в личные сообщения ссылку на эту переписку.

Кому писать и как — знает `admin_notifier`: поводов звать администратора несколько, и
правило у всех одно. Никого не нашли или users-service молчит — ответ человеку всё
равно уходит, а вызов остаётся видимым на сайте: потерять обращение хуже, чем не
доставить уведомление.
"""

from __future__ import annotations

import logging
from typing import Any

from src.config import DEFAULT_PUBLIC_SITE_URL, normalize_public_site_url
from src.services.admin_notifier import ADMIN_ROLE_CODE, notify_admins
from src.services.bot_replies import BotReplier
from src.services.channels import CHANNEL_MAX, ChannelRegistry
from src.services.users_client import UsersClient

logger = logging.getLogger(__name__)


__all__ = ["ADMIN_ROLE_CODE", "AdminHelpService", "DIALOG_EVENT_TEXT", "REPLY_MESSAGE"]

REPLY_MESSAGE = "Администратор скоро ответит, ожидайте"

DIALOG_EVENT_TEXT = "Вызван администратор (/admin_help)"


class AdminHelpService(BotReplier):
    def __init__(
        self,
        client: Any,
        users_client: UsersClient,
        channels: ChannelRegistry,
        *,
        channel: str = CHANNEL_MAX,
        dialog_service: Any | None = None,
        site_url: str = DEFAULT_PUBLIC_SITE_URL,
    ) -> None:
        super().__init__(client, channel=channel, dialog_service=dialog_service)
        self.users_client = users_client
        self.channels = channels
        self.site_url = normalize_public_site_url(site_url)

    async def handle_command(self, user_id: int) -> dict[str, Any]:
        dialog = await self._flag_dialog(user_id)
        await self.send({"user_id": int(user_id)}, REPLY_MESSAGE)
        notified = await self._notify_admins(dialog)
        return {
            "status": "ok",
            "dialog_id": getattr(dialog, "id", None),
            "notified": notified,
        }

    async def _flag_dialog(self, user_id: int) -> Any:
        if self.dialog_service is None:
            return None
        try:
            return await self.dialog_service.request_admin_help(
                channel=self.channel, user_id=int(user_id), text=DIALOG_EVENT_TEXT
            )
        except Exception:  # noqa: BLE001
            logger.warning("admin help not recorded in the dialog", exc_info=True)
            return None

    async def _notify_admins(self, dialog: Any) -> int:
        return await notify_admins(
            self.users_client,
            self.channels,
            self._notification_text(dialog),
            context=f"admin help, dialog_id={getattr(dialog, 'id', None)}",
        )

    def _notification_text(self, dialog: Any) -> str:
        who = str(getattr(dialog, "counterpart_name", "") or "").strip()
        lines = [
            f"🔴 Вызов администратора в переписке с ботом: {who}"
            if who
            else "🔴 В переписке с ботом вызвали администратора"
        ]
        link = self._dialog_link(dialog)
        if link:
            lines += ["", link]
        return "\n".join(lines)

    def _dialog_link(self, dialog: Any) -> str:
        """Возвращает прямую ссылку на переписку в production-портале."""
        dialog_id = getattr(dialog, "id", None)
        if not isinstance(dialog_id, int):
            return ""
        return f"{self.site_url}/dialogs/{dialog_id}"
