from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

CHANNEL_MAX = "max"
CHANNEL_TELEGRAM = "telegram"


CHANNEL_LABELS: dict[str, str] = {CHANNEL_MAX: "MAX", CHANNEL_TELEGRAM: "Telegram"}


def channel_label(name: str) -> str:
    """Возвращает отображаемое имя канала."""
    return CHANNEL_LABELS.get(name, name)


@dataclass(slots=True)
class MessengerChannel:

    name: str
    client: Any
    plan_id_attr: str
    plan_message_id_attr: str
    log_id_field: str
    # Атрибут строки плана с адресом беседы.
    plan_chat_id_attr: str | None = None

    def recipient_id(self, plan: Any) -> int | None:
        """Возвращает идентификатор получателя в канале."""
        raw = getattr(plan, self.plan_id_attr, None)
        return int(raw) if raw is not None else None

    def chat_id(self, plan: Any) -> str | None:
        """Возвращает адрес беседы, если строка плана адресована чату."""
        if self.plan_chat_id_attr is None:
            return None
        raw = getattr(plan, self.plan_chat_id_attr, None)
        return str(raw) if raw else None

    def target(self, plan: Any) -> dict[str, Any] | None:
        """Куда слать эту строку плана в этом канале.

        Беседа и человек -- разные адреса одного и того же API, и решать между
        ними должен канал: он один знает, какие поля строки плана ему принадлежат.
        """
        chat_id = self.chat_id(plan)
        if chat_id is not None:
            return {"chat_id": chat_id}
        recipient_id = self.recipient_id(plan)
        if recipient_id is not None:
            return {"user_id": recipient_id}
        return None

    def log_address(self, log: Any) -> int | str | None:
        """Адрес уже отправленного сообщения -- для правки и отзыва.

        То же решение, что и в `target()`, но по записи журнала: у беседы адрес
        лежит в `recipient_chat_id`, а поле получателя пусто, и читать его
        вслепую значило бы не найти ни одного чатового сообщения. Строка --
        беседа, число -- человек.
        """
        if self.plan_chat_id_attr is not None:
            chat_id = getattr(log, "recipient_chat_id", None)
            if chat_id:
                return str(chat_id)
        raw = getattr(log, self.log_id_field, None)
        return int(raw) if raw is not None else None

    async def send(
        self,
        recipient: int | dict[str, Any],
        text: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> Any:
        target = recipient if isinstance(recipient, dict) else {"user_id": recipient}
        send = (
            getattr(self.client, "send_with_attachment_retry", None)
            or self.client.send_message
        )
        return await send(
            target, text, attachments=attachments, keyboard=keyboard
        )

    async def edit(
        self,
        message_id: str | int,
        text: str,
        *,
        chat_id: int | str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        keyboard: list[Any] | None = None,
    ) -> Any:
        if self.name == CHANNEL_MAX:
            return await self.client.edit_message(
                message_id, text, attachments=attachments, keyboard=keyboard
            )
        return await self.client.edit_message(
            message_id,
            text,
            attachments=attachments,
            keyboard=keyboard,
            chat_id=chat_id,
        )

    async def delete(
        self, message_id: str | int, *, chat_id: int | str | None = None
    ) -> Any:
        if self.name == CHANNEL_MAX:
            return await self.client.delete_message(message_id)
        return await self.client.delete_message(message_id, chat_id=chat_id)


def max_channel(client: Any) -> MessengerChannel:
    """Создаёт канал MAX."""
    return MessengerChannel(
        name=CHANNEL_MAX,
        client=client,
        plan_id_attr="recipient_max_user_id",
        plan_message_id_attr="max_message_id",
        log_id_field="recipient_max_user_id",
        plan_chat_id_attr="recipient_chat_id",
    )


def telegram_channel(client: Any) -> MessengerChannel:
    """Создаёт канал Telegram."""
    return MessengerChannel(
        name=CHANNEL_TELEGRAM,
        client=client,
        plan_id_attr="recipient_telegram_user_id",
        plan_message_id_attr="telegram_message_id",
        log_id_field="recipient_telegram_user_id",
        plan_chat_id_attr="recipient_chat_id",
    )


class ChannelRegistry:

    def __init__(self, channels: list[MessengerChannel]) -> None:
        self._channels = channels
        self._by_name = {channel.name: channel for channel in channels}

    @classmethod
    def max_only(cls, client: Any) -> "ChannelRegistry":
        return cls([max_channel(client)])

    @classmethod
    def build(
        cls, max_client: Any, telegram_client: Any | None = None
    ) -> "ChannelRegistry":
        channels = [max_channel(max_client)]
        if telegram_client is not None:
            channels.append(telegram_channel(telegram_client))
        return cls(channels)

    def __iter__(self) -> Iterator[MessengerChannel]:
        return iter(self._channels)

    @property
    def names(self) -> list[str]:
        """Возвращает имена доступных каналов."""
        return [channel.name for channel in self._channels]

    def get(self, name: str | None) -> MessengerChannel:
        if name and name in self._by_name:
            return self._by_name[name]
        return self._by_name[CHANNEL_MAX]

    def has(self, name: str) -> bool:
        return name in self._by_name

    def for_plan(self, plan: Any) -> list[MessengerChannel]:
        """Каналы, в которых у этой строки плана есть адрес.

        Для человека возможны сразу обе привязки. Беседа принадлежит ровно
        одному каналу из её метаданных; старые строки без канала остаются MAX.
        """
        if getattr(plan, "recipient_chat_id", None):
            meta = getattr(plan, "recipient_meta", None) or {}
            channel = self._by_name.get(str(meta.get("channel") or CHANNEL_MAX))
            if channel is None or channel.target(plan) is None:
                return []
            return [channel]
        return [
            channel for channel in self._channels if channel.target(plan) is not None
        ]
