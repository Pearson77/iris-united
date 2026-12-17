"""Хранит абитуриентов, запустивших бота по QR-коду со стенда."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Dialog, Entrant, dialog_key_for_messenger


def _text(value: Any, limit: int = 255) -> str:
    return str(value or "").strip()[:limit]


class EntrantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- чтение -----------------------------------------------------------------------

    @staticmethod
    def _apply_filters(query, *, search: str | None, channel: str | None):
        if channel:
            query = query.where(Entrant.channel == channel)
        if search:
            like = f"%{search.strip()}%"
            query = query.where(
                or_(
                    Entrant.messenger_name.ilike(like),
                    Entrant.first_name.ilike(like),
                    Entrant.last_name.ilike(like),
                    Entrant.username.ilike(like),
                )
            )
        return query

    async def list(
        self,
        *,
        search: str | None = None,
        channel: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Entrant]:
        query = self._apply_filters(select(Entrant), search=search, channel=channel)
        # Свежие сверху: список смотрят во время дня открытых дверей, и новый скан
        # должен быть виден сразу.
        query = query.order_by(Entrant.last_started_at.desc(), Entrant.id.desc())
        result = await self.session.execute(query.limit(limit).offset(offset))
        return list(result.scalars().all())

    async def count(
        self, *, search: str | None = None, channel: str | None = None
    ) -> int:
        query = self._apply_filters(
            select(func.count(Entrant.id)), search=search, channel=channel
        )
        return int((await self.session.execute(query)).scalar_one())

    async def count_by_channel(self) -> dict[str, int]:
        result = await self.session.execute(
            select(Entrant.channel, func.count(Entrant.id)).group_by(Entrant.channel)
        )
        return {str(channel): int(total) for channel, total in result.all()}

    async def list_all(self) -> list[Entrant]:
        result = await self.session.execute(
            select(Entrant).order_by(Entrant.messenger_name, Entrant.id)
        )
        return list(result.scalars().all())

    async def get_by_messenger(self, channel: str, user_id: int) -> Entrant | None:
        result = await self.session.execute(
            select(Entrant).where(
                Entrant.channel == channel, Entrant.messenger_user_id == int(user_id)
            )
        )
        return result.scalar_one_or_none()

    async def dialog_ids(self, entrants: list[Entrant]) -> dict[int, int]:
        """Переписки абитуриентов с ботом: `entrant.id -> dialog.id`."""
        keys = {
            dialog_key_for_messenger(item.channel, item.messenger_user_id): item.id
            for item in entrants
        }
        if not keys:
            return {}
        result = await self.session.execute(
            select(Dialog.dialog_key, Dialog.id).where(Dialog.dialog_key.in_(keys))
        )
        return {keys[key]: int(dialog_id) for key, dialog_id in result.all()}

    # -- запись -----------------------------------------------------------------------

    async def register_start(
        self, channel: str, user_id: int, user: dict[str, Any]
    ) -> tuple[Entrant, bool]:
        """Записывает запуск бота. Второй элемент -- впервые ли человек пришёл."""
        existing = await self.get_by_messenger(channel, user_id)
        if existing is not None:
            self._touch(existing, user)
            await self.session.commit()
            return existing, False

        now = datetime.now(UTC)
        entrant = Entrant(
            channel=channel,
            messenger_user_id=int(user_id),
            start_count=1,
            first_started_at=now,
            last_started_at=now,
        )
        self._fill_names(entrant, user)
        self.session.add(entrant)
        try:
            await self.session.commit()
        except IntegrityError:
            # Два запуска подряд (MAX присылает и `bot_started`, и сообщение
            # `/start`) могут прийти одновременно: второй увидит строку первого.
            await self.session.rollback()
            existing = await self.get_by_messenger(channel, user_id)
            if existing is None:
                raise
            self._touch(existing, user)
            await self.session.commit()
            return existing, False
        return entrant, True

    async def delete(self, entrant_id: int) -> bool:
        result = await self.session.execute(
            delete(Entrant).where(Entrant.id == int(entrant_id))
        )
        await self.session.commit()
        return bool(result.rowcount)

    # -- служебное --------------------------------------------------------------------

    @classmethod
    def _touch(cls, entrant: Entrant, user: dict[str, Any]) -> None:
        entrant.start_count = int(entrant.start_count or 0) + 1
        entrant.last_started_at = datetime.now(UTC)
        cls._fill_names(entrant, user)

    @staticmethod
    def _fill_names(entrant: Entrant, user: dict[str, Any]) -> None:
        # Пустое поле из апдейта не затирает известное: MAX присылает в разных
        # событиях разный набор полей пользователя.
        first_name = _text(user.get("first_name"))
        last_name = _text(user.get("last_name"))
        username = _text(user.get("username")).lstrip("@")
        name = _text(user.get("name")) or " ".join(
            part for part in (first_name, last_name) if part
        )
        if name:
            entrant.messenger_name = name
        if first_name:
            entrant.first_name = first_name
        if last_name:
            entrant.last_name = last_name
        if username:
            entrant.username = username
