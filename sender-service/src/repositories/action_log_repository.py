from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import ActionLog


class ActionLogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _apply_filters(
        self,
        stmt,
        *,
        action: str | None = None,
        entity_type: str | None = None,
        actor_type: str | None = None,
        actor_name: str | None = None,
        actor_id: int | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        search: str | None = None,
    ):
        if action:
            stmt = stmt.where(ActionLog.action == action)
        if entity_type:
            stmt = stmt.where(ActionLog.entity_type == entity_type)
        if actor_type:
            stmt = stmt.where(ActionLog.actor_type == actor_type)
        if actor_name:
            stmt = stmt.where(ActionLog.actor_name.ilike(f"%{actor_name}%"))
        if actor_id is not None:
            stmt = stmt.where(ActionLog.actor_id == actor_id)
        if created_from is not None:
            stmt = stmt.where(ActionLog.created_at >= created_from)
        if created_to is not None:
            stmt = stmt.where(ActionLog.created_at <= created_to)
        if search:
            stmt = stmt.where(ActionLog.summary.ilike(f"%{search}%"))
        return stmt

    async def create(self, **kwargs: Any) -> ActionLog:
        log = ActionLog(**kwargs)
        self.session.add(log)
        await self.session.flush()
        return log

    async def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        action: str | None = None,
        entity_type: str | None = None,
        actor_type: str | None = None,
        actor_name: str | None = None,
        actor_id: int | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        search: str | None = None,
    ) -> list[ActionLog]:
        stmt = select(ActionLog)
        stmt = self._apply_filters(
            stmt,
            action=action,
            entity_type=entity_type,
            actor_type=actor_type,
            actor_name=actor_name,
            actor_id=actor_id,
            created_from=created_from,
            created_to=created_to,
            search=search,
        ).order_by(ActionLog.created_at.desc(), ActionLog.id.desc())
        result = await self.session.scalars(stmt.offset(offset).limit(limit))
        return list(result)

    async def count(
        self,
        *,
        action: str | None = None,
        entity_type: str | None = None,
        actor_type: str | None = None,
        actor_name: str | None = None,
        actor_id: int | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        search: str | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(ActionLog)
        stmt = self._apply_filters(
            stmt,
            action=action,
            entity_type=entity_type,
            actor_type=actor_type,
            actor_name=actor_name,
            actor_id=actor_id,
            created_from=created_from,
            created_to=created_to,
            search=search,
        )
        result = await self.session.scalar(stmt)
        return int(result or 0)
