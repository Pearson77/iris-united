"""Хранит беседы мессенджера и их привязку к учебным группам.

Записи не удаляются при выходе бота из беседы: привязка к группе и история
рассылок должны его пережить. Отсутствие бота — это `bot_status`, а не отсутствие
строки.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    CHAT_BOT_ACTIVE,
    CHAT_SYNC_ERROR,
    CHAT_SYNC_OK,
    Conversation,
    now_utc,
)

# Поля, которые целиком принадлежат MAX: они переписываются на каждой сверке, и
# редактировать их руками бессмысленно — следующая сверка вернёт значение обратно.
_SYNCED_FIELDS = (
    "title",
    "chat_type",
    "link",
    "description",
    "owner_user_id",
    "participants_count",
)


class ChatRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> list[Conversation]:
        result = await self.session.scalars(
            select(Conversation).order_by(Conversation.name, Conversation.id)
        )
        return list(result)

    async def get_by_id(self, chat_id: int) -> Conversation | None:
        return await self.session.get(Conversation, chat_id)

    async def get_by_ids(self, chat_ids: Iterable[int]) -> list[Conversation]:
        ids = [int(value) for value in chat_ids]
        if not ids:
            return []
        result = await self.session.scalars(
            select(Conversation).where(Conversation.id.in_(ids))
        )
        return list(result)

    async def get_by_max_chat_id(self, max_chat_id: str) -> Conversation | None:
        return await self.session.scalar(
            select(Conversation).where(Conversation.max_chat_id == str(max_chat_id))
        )

    async def get_by_study_group_ids(
        self, group_ids: Iterable[int], *, only_active: bool = True
    ) -> list[Conversation]:
        """Чаты учебных групп — то, чем рассылка заменяет личные сообщения."""
        ids = [int(value) for value in group_ids]
        if not ids:
            return []
        query = select(Conversation).where(Conversation.study_group_id.in_(ids))
        if only_active:
            query = query.where(Conversation.is_active.is_(True))
        result = await self.session.scalars(query)
        return list(result)

    async def get_by_study_group_id(
        self, group_id: int, *, channel: str | None = None
    ) -> Conversation | None:
        query = select(Conversation).where(
            Conversation.study_group_id == int(group_id)
        )
        if channel is not None:
            query = query.where(Conversation.channel == channel)
        return await self.session.scalar(query.order_by(Conversation.id))

    def add(self, chat: Conversation) -> Conversation:
        self.session.add(chat)
        return chat

    async def delete(self, chat: Conversation) -> None:
        await self.session.delete(chat)

    @staticmethod
    def apply_snapshot(chat: Conversation, snapshot: dict[str, Any]) -> None:
        """Переносит в запись то, что рассказал о беседе мессенджер."""
        for field in _SYNCED_FIELDS:
            if field in snapshot:
                setattr(chat, field, snapshot[field])
        last_event_at = snapshot.get("last_event_at")
        if last_event_at:
            chat.last_event_at = _parse_iso(last_event_at)
        # Первое же имя из MAX подставляется как подпись, если своей ещё не дали:
        # ручной ввод требует названия до того, как беседа впервые синхронизирована.
        if not chat.name and chat.title:
            chat.name = chat.title

    @staticmethod
    def mark_synced(chat: Conversation, *, bot_status: str, error: str = "") -> None:
        chat.bot_status = bot_status
        chat.is_active = bot_status == CHAT_BOT_ACTIVE
        chat.synced_at = now_utc()
        chat.sync_status = CHAT_SYNC_OK if not error else CHAT_SYNC_ERROR
        chat.sync_error = error[:2000]

    async def flush(self) -> None:
        await self.session.flush()

    async def commit(self) -> None:
        await self.session.commit()


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
