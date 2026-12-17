from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import BroadcastLog


class LogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, limit: int = 100, offset: int = 0) -> list[BroadcastLog]:
        result = await self.session.scalars(
            select(BroadcastLog)
            .order_by(BroadcastLog.sent_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result)
