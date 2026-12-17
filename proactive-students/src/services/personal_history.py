"""Read the live ledger once; never add semester snapshots or prize reservations."""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import PointTransaction
from src.services.canonical_identities import canonical_id, canonical_ids


async def initiative_summary(session: AsyncSession, profile_ids: list[int]) -> dict:
    ids = list(dict.fromkeys(profile_ids))
    if not ids:
        return {"items": []}
    mapping = await canonical_ids(session, ids)
    rows = (await session.execute(
        select(PointTransaction.profile_id, func.sum(PointTransaction.points))
        .where(PointTransaction.profile_id.in_(set(mapping.values())))
        .group_by(PointTransaction.profile_id)
    )).all()
    totals = {pid: float(total or 0) for pid, total in rows}
    return {"items": [{"profile_id": pid, "earned": totals.get(mapping[pid], 0)} for pid in ids]}


async def initiative_history(session: AsyncSession, profile_id: int, *, before_id: int | None, limit: int) -> dict:
    profile_id = await canonical_id(session, profile_id)
    total = float(await session.scalar(
        select(func.coalesce(func.sum(PointTransaction.points), 0))
        .where(PointTransaction.profile_id == profile_id)
    ) or 0)
    query = select(PointTransaction).where(PointTransaction.profile_id == profile_id)
    if before_id is not None:
        query = query.where(PointTransaction.id < before_id)
    rows = list((await session.scalars(query.order_by(PointTransaction.id.desc()).limit(limit + 1))).all())
    page = rows[:limit]
    return {
        "profile_id": profile_id,
        "earned": total,
        "period": "all_time",
        "items": [{
            "id": row.id, "source": row.source, "source_ref": row.source_ref,
            "title": row.title, "comment": row.comment, "points": float(row.points),
            "created_at": row.created_at.isoformat(),
        } for row in page],
        "next_before_id": page[-1].id if len(rows) > limit else None,
    }
