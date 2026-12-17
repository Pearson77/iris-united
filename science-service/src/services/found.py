"""«Найденные статьи»: подтверждение и отклонение находок.

Перенос `SyncInboxService` портала (List, Confirm, Reject, Update). Переход
PENDING -> CONFIRMED/REJECTED -- атомарный compare-and-set одним UPDATE с
условием на статус: из двух параллельных подтверждений статью создаёт одно.
"""

from __future__ import annotations

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    FOUND_CONFIRMED,
    FOUND_PENDING,
    FOUND_REJECTED,
    FoundPublication,
    Publication,
    now_utc,
)
from src.matching.fuzzy import MIN_CONFIDENCE
from src.services.materialize import materialize

CONFIDENCE_BANDS = ("high", "medium", "low")


def confidence_filter(band: str):
    """Высокая >= 0.9, средняя [0.75, 0.9). Старый фильтр low всегда пуст."""
    score = FoundPublication.confidence_score
    if band == "high":
        return score >= 0.9
    if band == "medium":
        return and_(score >= MIN_CONFIDENCE, score < 0.9)
    if band == "low":
        return score < 0.7
    return None


async def list_found(
    session: AsyncSession,
    *,
    profile_ids: set[int] | None,
    status: str | None,
    search: str = "",
    confidence: str = "",
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[FoundPublication], int]:
    query = select(FoundPublication).where(FoundPublication.confidence_score >= MIN_CONFIDENCE)
    if profile_ids is not None:
        if not profile_ids:
            return [], 0
        query = query.where(FoundPublication.profile_id.in_(profile_ids))
    if status:
        query = query.where(FoundPublication.status == status)
    if search.strip():
        like = f"%{search.strip()}%"
        query = query.where(
            or_(
                FoundPublication.title.ilike(like),
                FoundPublication.authors.ilike(like),
                FoundPublication.doi.ilike(like),
                FoundPublication.full_name.ilike(like),
            )
        )
    band = confidence_filter(confidence)
    if band is not None:
        query = query.where(band)
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = (
        await session.execute(
            query.order_by(FoundPublication.created_at.desc(), FoundPublication.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return list(rows), int(total)


async def confirm_item(
    session: AsyncSession, found_id: int, *, decided_by: int | None
) -> Publication | None:
    """Подтверждает находку; None -- если она уже не ждёт решения."""
    claimed = await session.execute(
        update(FoundPublication)
        .where(FoundPublication.id == found_id, FoundPublication.status == FOUND_PENDING,
               FoundPublication.confidence_score >= MIN_CONFIDENCE)
        .values(status=FOUND_CONFIRMED, decided_by_profile_id=decided_by, decided_at=now_utc())
    )
    if claimed.rowcount != 1:
        return None
    item = await session.get(FoundPublication, found_id, populate_existing=True)
    publication = await materialize(session, item)
    publication.is_confirmed = True
    item.publication_id = publication.id
    await session.flush()
    return publication


async def reject_item(session: AsyncSession, found_id: int, *, decided_by: int | None) -> bool:
    rejected = await session.execute(
        update(FoundPublication)
        .where(FoundPublication.id == found_id, FoundPublication.status == FOUND_PENDING)
        .values(status=FOUND_REJECTED, decided_by_profile_id=decided_by, decided_at=now_utc())
    )
    return rejected.rowcount == 1
