from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.db.models import BroadcastRecurrence
from src.repositories.broadcast_repository import BroadcastRepository


class BroadcastRecurrenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(
        self,
        *,
        author_id: int | None = None,
        is_active: bool | None = None,
        scope_author_id: int | None = None,
        scope_subdivision_ids: set[int] | None = None,
    ) -> list[BroadcastRecurrence]:
        """Расписания рассылок в области доступа читателя.

        Область считается по самой рассылке, а не по автору расписания: шаблон
        живёт вместе со своей рассылкой, и разводить их видимость значило бы
        показывать расписание того, что человек открыть не может. Условия те же,
        что и у списка рассылок (`BroadcastRepository._apply_scope_filter`).
        """
        query = select(BroadcastRecurrence).options(
            selectinload(BroadcastRecurrence.broadcast)
        )
        if author_id is not None:
            query = query.where(BroadcastRecurrence.created_by_id == author_id)
        if is_active is not None:
            query = query.where(BroadcastRecurrence.is_active == is_active)
        if scope_author_id is not None or scope_subdivision_ids is not None:
            query = query.where(
                BroadcastRecurrence.broadcast_id.in_(
                    BroadcastRepository.scoped_broadcast_ids(
                        scope_author_id=scope_author_id,
                        scope_subdivision_ids=scope_subdivision_ids,
                    )
                )
            )
        result = await self.session.scalars(
            query.order_by(BroadcastRecurrence.created_at.desc())
        )
        return list(result)

    async def get_by_id(self, recurrence_id: int) -> BroadcastRecurrence | None:
        result = await self.session.scalars(
            select(BroadcastRecurrence)
            .options(selectinload(BroadcastRecurrence.broadcast))
            .filter(BroadcastRecurrence.id == recurrence_id)
        )
        return result.first()

    async def list_due(self, now: datetime) -> list[BroadcastRecurrence]:
        result = await self.session.scalars(
            select(BroadcastRecurrence)
            .options(selectinload(BroadcastRecurrence.broadcast))
            .filter(BroadcastRecurrence.is_active.is_(True))
            .filter(BroadcastRecurrence.next_run_at.is_not(None))
            .filter(BroadcastRecurrence.next_run_at <= now)
            .order_by(BroadcastRecurrence.next_run_at.asc())
        )
        return list(result)

    async def create(self, **kwargs: Any) -> BroadcastRecurrence:
        recurrence = BroadcastRecurrence(**kwargs)
        self.session.add(recurrence)
        await self.session.flush()
        return recurrence

    async def update(
        self, recurrence: BroadcastRecurrence, **kwargs: Any
    ) -> BroadcastRecurrence:
        for key, value in kwargs.items():
            setattr(recurrence, key, value)
        await self.session.flush()
        return recurrence

    async def delete(self, recurrence: BroadcastRecurrence) -> None:
        await self.session.delete(recurrence)
        await self.session.flush()
