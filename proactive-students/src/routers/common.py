"""Общее для маршрутов раздела: журнал действий, уведомления, выбор семестра."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from src.app_logger import get_app_logger
from src.authorization import ProactiveContext
from src.db.models import Semester
from src.services.ledger import default_semester

logger = logging.getLogger(__name__)


def journal(
    context: ProactiveContext,
    *,
    action: str,
    entity_type: str,
    entity_id: int | str | None,
    summary: str,
    details: dict[str, Any] | None = None,
) -> None:
    get_app_logger().action(
        actor_type="user",
        actor_id=context.actor_id,
        actor_name=context.actor_name,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        summary=summary,
        details_json=details or {},
    )


async def notify(sender_client, profile_id: int, text: str) -> None:
    if sender_client is None:
        return
    delivered = await sender_client.notify(profile_id, text)
    if not delivered:
        logger.info("proactive notification was not delivered: profile_id=%s", profile_id)


async def resolve_semester(session: AsyncSession, semester_id: int | None) -> Semester | None:
    """Запрошенный семестр, а без параметра — идущий (или последний)."""
    if semester_id is None:
        return await default_semester(session)
    semester = await session.get(Semester, semester_id)
    if semester is None:
        raise HTTPException(status_code=404, detail="Семестр не найден")
    return semester
